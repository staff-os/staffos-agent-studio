"""Workspace tokens: what they grant, when they stop granting it, and what leaks.

A credential's tests are mostly about the negative space -- what must *not* come back, what must
not be distinguishable, what must stop working the moment somebody says so. So most of this file
checks refusals rather than the happy path, which is one assertion.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import uuid4

import flask
import pytest
from sqlalchemy.orm import Session

from controllers.staffos import public_api
from libs.datetime_utils import naive_utc_now
from staffos.managed import token_service
from staffos.managed.api_service import ManagedTokensApi, token_to_dict
from staffos.managed.errors import InvalidTokenError, TokenNotFoundError

TENANT = str(uuid4())
OTHER_TENANT = str(uuid4())


@pytest.fixture
def tenant() -> str:
    """A workspace of this test's own.

    The unit-test SQLite database is shared for the whole session and committed rows outlive the
    test that wrote them, so anything that asserts on a *listing* has to ask about a workspace
    nothing else has touched.
    """
    return str(uuid4())


# ------------------------------------------------------------------ minting


def test_minting_returns_a_plaintext_the_row_does_not_contain(sqlite_session: Session) -> None:
    token, plaintext = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci")
    sqlite_session.commit()

    assert plaintext.startswith(token_service.TOKEN_PREFIX)
    # The secret itself is nowhere on the row -- only its digest and a display prefix.
    assert plaintext not in (token.token_hash, token.token_prefix)
    assert token.token_hash == token_service.hash_token(plaintext)
    assert plaintext.startswith(token.token_prefix)


def test_two_tokens_never_share_a_secret(sqlite_session: Session) -> None:
    secrets = {token_service.mint(sqlite_session, tenant_id=TENANT, name=f"t{i}")[1] for i in range(20)}
    assert len(secrets) == 20


def test_the_serialized_shape_carries_no_secret(sqlite_session: Session) -> None:
    """A later endpoint reusing this serializer must not be able to leak the token by accident."""
    token, plaintext = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci")
    sqlite_session.commit()

    dumped = token_to_dict(token)
    assert plaintext not in str(dumped)
    assert "token" not in dumped


def test_serialized_timestamps_say_which_zone_they_are_in(sqlite_session: Session) -> None:
    """Naive columns must not reach a client as naive strings.

    The columns are UTC by convention, but the convention does not travel over the wire. A
    browser reads a zoneless ISO string as local time, so an expiry served that way is wrong by
    the reader's own offset -- and wrong in the direction that lets an expired token look live.
    """
    token, _ = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci", expires_in_days=30)
    sqlite_session.commit()

    dumped = token_to_dict(token)
    for field in ("created_at", "expires_at"):
        assert dumped[field] is not None
        assert datetime.fromisoformat(dumped[field]).utcoffset() == timedelta(0), field


def test_only_the_creation_response_carries_the_secret(tenant: str) -> None:
    created = ManagedTokensApi.create(tenant_id=tenant, name="ci")
    assert created["token"].startswith(token_service.TOKEN_PREFIX)

    listed = ManagedTokensApi.list(tenant_id=tenant)["data"]
    assert [row["id"] for row in listed] == [created["id"]]
    assert created["token"] not in str(listed)


def test_an_expiry_is_only_set_when_one_is_asked_for(sqlite_session: Session) -> None:
    """The default is no expiry -- see token_service for why that beats a policy nobody renews."""
    forever, _ = token_service.mint(sqlite_session, tenant_id=TENANT, name="forever")
    limited, _ = token_service.mint(sqlite_session, tenant_id=TENANT, name="limited", expires_in_days=30)

    assert forever.expires_at is None
    assert limited.expires_at is not None
    assert timedelta(days=29) < (limited.expires_at - naive_utc_now()) <= timedelta(days=30)


# ----------------------------------------------------------- authentication


def test_a_live_token_resolves_to_its_tenant(sqlite_session: Session) -> None:
    _, plaintext = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci")
    sqlite_session.commit()

    assert token_service.authenticate(sqlite_session, plaintext).tenant_id == TENANT


@pytest.mark.parametrize("presented", ["", "   ", "evsk-nope", "not-even-a-token"])
def test_a_token_no_row_matches_is_refused(sqlite_session: Session, presented: str) -> None:
    with pytest.raises(InvalidTokenError):
        token_service.authenticate(sqlite_session, presented)


def test_a_revoked_token_stops_working(sqlite_session: Session) -> None:
    token, plaintext = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci")
    sqlite_session.commit()
    token_service.revoke(sqlite_session, tenant_id=TENANT, token_id=token.id)
    sqlite_session.commit()

    with pytest.raises(InvalidTokenError):
        token_service.authenticate(sqlite_session, plaintext)


def test_an_expired_token_stops_working_but_one_that_has_not_expired_does_not(sqlite_session: Session) -> None:
    token, plaintext = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci", expires_in_days=1)
    sqlite_session.commit()

    assert token_service.authenticate(sqlite_session, plaintext).id == token.id

    # Exactly at the deadline counts as expired: otherwise the expiry only takes effect after it
    # has already passed, which is the same bug as a budget enforced with `>`.
    with pytest.raises(InvalidTokenError):
        token_service.authenticate(sqlite_session, plaintext, now=token.expires_at)


def test_every_rejection_says_the_same_thing(sqlite_session: Session) -> None:
    """Distinguishing them would make the endpoint an oracle for which guesses name real rows."""
    revoked, revoked_plaintext = token_service.mint(sqlite_session, tenant_id=TENANT, name="revoked")
    expired, expired_plaintext = token_service.mint(sqlite_session, tenant_id=TENANT, name="expired")
    expired.expires_at = naive_utc_now() - timedelta(seconds=1)
    sqlite_session.commit()
    token_service.revoke(sqlite_session, tenant_id=TENANT, token_id=revoked.id)
    sqlite_session.commit()

    messages = set()
    for presented in (revoked_plaintext, expired_plaintext, "evsk-unknown"):
        with pytest.raises(InvalidTokenError) as raised:
            token_service.authenticate(sqlite_session, presented)
        messages.add(raised.value.message)
    assert len(messages) == 1


# -------------------------------------------------------------- bookkeeping


def test_usage_is_stamped_once_then_left_alone_until_the_interval_passes(sqlite_session: Session) -> None:
    """A write per authenticated request would make this the busiest row in the table."""
    token, _ = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci")
    sqlite_session.commit()

    first = naive_utc_now()
    token_service.touch(sqlite_session, token, now=first)
    sqlite_session.commit()
    sqlite_session.refresh(token)
    assert token.last_used_at == first

    token_service.touch(sqlite_session, token, now=first + timedelta(seconds=token_service.TOUCH_INTERVAL_SECONDS - 1))
    sqlite_session.commit()
    sqlite_session.refresh(token)
    assert token.last_used_at == first

    later = first + timedelta(seconds=token_service.TOUCH_INTERVAL_SECONDS + 1)
    token_service.touch(sqlite_session, token, now=later)
    sqlite_session.commit()
    sqlite_session.refresh(token)
    assert token.last_used_at == later


def test_revoking_twice_keeps_the_first_timestamp(sqlite_session: Session) -> None:
    """When it stopped working is the fact an incident review wants; a re-revoke must not move it."""
    token, _ = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci")
    sqlite_session.commit()

    first = token_service.revoke(sqlite_session, tenant_id=TENANT, token_id=token.id).revoked_at
    again = token_service.revoke(sqlite_session, tenant_id=TENANT, token_id=token.id).revoked_at
    assert first == again


def test_a_token_belongs_to_one_tenant_and_no_other_may_revoke_it(sqlite_session: Session) -> None:
    token, _ = token_service.mint(sqlite_session, tenant_id=TENANT, name="ci")
    sqlite_session.commit()

    with pytest.raises(TokenNotFoundError):
        token_service.revoke(sqlite_session, tenant_id=OTHER_TENANT, token_id=token.id)


def test_a_listing_hides_revoked_tokens_unless_asked(sqlite_session: Session, tenant: str) -> None:
    live, _ = token_service.mint(sqlite_session, tenant_id=tenant, name="live")
    dead, _ = token_service.mint(sqlite_session, tenant_id=tenant, name="dead")
    sqlite_session.commit()
    token_service.revoke(sqlite_session, tenant_id=tenant, token_id=dead.id)
    sqlite_session.commit()

    assert {t.id for t in token_service.list_tokens(sqlite_session, tenant_id=tenant)} == {live.id}
    assert {t.id for t in token_service.list_tokens(sqlite_session, tenant_id=tenant, include_revoked=True)} == {
        live.id,
        dead.id,
    }


# ------------------------------------------------------------- the http edge


@pytest.fixture
def app() -> flask.Flask:
    return flask.Flask(__name__)


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("Bearer evsk-abc", "evsk-abc"),
        ("bearer evsk-abc", "evsk-abc"),  # the scheme token is case-insensitive by definition
        ("BEARER evsk-abc", "evsk-abc"),
        ("Basic evsk-abc", ""),  # a different scheme is not a token we may read
        ("evsk-abc", ""),  # no scheme at all
        ("", ""),
    ],
)
def test_the_bearer_header_is_read_the_way_the_spec_defines_it(app: flask.Flask, header: str, expected: str) -> None:
    with app.test_request_context(headers={"Authorization": header} if header else {}):
        assert public_api._bearer() == expected


def test_a_switched_off_surface_looks_like_one_that_never_existed(
    app: flask.Flask, config_overrides, monkeypatch: pytest.MonkeyPatch
) -> None:
    """404, not 403: probing must not reveal that the feature is here but disabled."""
    config_overrides(STAFFOS_MANAGED_PUBLIC_API_ENABLED=False, STAFFOS_MANAGED_AGENTS_ENABLED=True)
    monkeypatch.setattr(ManagedTokensApi, "authenticate", staticmethod(lambda **_: TENANT))

    handler = public_api.token_required(lambda **_: ({"ok": True}, 200))
    with app.test_request_context(headers={"Authorization": "Bearer evsk-abc"}):
        body, status = handler()
    assert status == 404
    assert body["reason"] == "not_found"


def test_a_rejected_token_answers_401_with_the_header_that_makes_it_one(
    app: flask.Flask, config_overrides, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_overrides(STAFFOS_MANAGED_PUBLIC_API_ENABLED=True, STAFFOS_MANAGED_AGENTS_ENABLED=True)

    def refuse(**_):
        raise InvalidTokenError("the token is not valid")

    monkeypatch.setattr(ManagedTokensApi, "authenticate", staticmethod(refuse))

    handler = public_api.token_required(lambda **_: ({"ok": True}, 200))
    with app.test_request_context(headers={"Authorization": "Bearer evsk-abc"}):
        body, status, headers = handler()
    assert status == 401
    assert body["reason"] == "invalid_token"
    assert headers["WWW-Authenticate"].startswith("Bearer ")


def test_an_authenticated_request_reaches_the_handler_with_its_tenant(
    app: flask.Flask, config_overrides, monkeypatch: pytest.MonkeyPatch
) -> None:
    config_overrides(STAFFOS_MANAGED_PUBLIC_API_ENABLED=True, STAFFOS_MANAGED_AGENTS_ENABLED=True)
    monkeypatch.setattr(ManagedTokensApi, "authenticate", staticmethod(lambda **_: TENANT))

    handler = public_api.token_required(lambda tenant_id: ({"tenant": tenant_id}, 200))
    with app.test_request_context(headers={"Authorization": "Bearer evsk-abc"}):
        body, status = handler()
    assert (body, status) == ({"tenant": TENANT}, 200)


# ------------------------------------------------------------ rate limiting


class _FakeLimiter:
    """Stands in for the Redis-backed sliding window; counts in memory instead."""

    seen: list[tuple[str, int, int]] = []

    def __init__(self, *, prefix: str, max_attempts: int, time_window: int) -> None:
        self.prefix = prefix
        self.max_attempts = max_attempts
        self.time_window = time_window
        _FakeLimiter.seen.append((prefix, max_attempts, time_window))

    counts: dict[str, int] = {}

    def is_rate_limited(self, key: str) -> bool:
        return _FakeLimiter.counts.get(f"{self.prefix}:{key}", 0) >= self.max_attempts

    def increment_rate_limit(self, key: str) -> None:
        composite = f"{self.prefix}:{key}"
        _FakeLimiter.counts[composite] = _FakeLimiter.counts.get(composite, 0) + 1

    def seconds_until_available(self, _key: str) -> int:
        return 42


@pytest.fixture
def fake_limiter(monkeypatch: pytest.MonkeyPatch) -> type[_FakeLimiter]:
    _FakeLimiter.seen = []
    _FakeLimiter.counts = {}
    monkeypatch.setattr(public_api, "RateLimiter", _FakeLimiter)
    return _FakeLimiter


@pytest.mark.usefixtures("fake_limiter")
def test_a_tenant_over_its_allowance_gets_429_and_a_retry_after(app: flask.Flask, config_overrides) -> None:
    """A 429 without Retry-After invites the immediate retry the limit exists to prevent."""
    config_overrides(STAFFOS_MANAGED_API_RATE_LIMIT_WRITE=2)
    handler = public_api.rate_limited(write=True)(lambda **_: ({"ok": True}, 200))

    with app.test_request_context():
        assert handler(tenant_id=TENANT)[1] == 200
        assert handler(tenant_id=TENANT)[1] == 200
        body, status, headers = handler(tenant_id=TENANT)

    assert status == 429
    assert body["reason"] == "rate_limited"
    assert headers["Retry-After"] == "42"


@pytest.mark.usefixtures("fake_limiter")
def test_one_tenant_running_hot_does_not_slow_another_down(app: flask.Flask, config_overrides) -> None:
    config_overrides(STAFFOS_MANAGED_API_RATE_LIMIT_WRITE=1)
    handler = public_api.rate_limited(write=True)(lambda **_: ({"ok": True}, 200))

    with app.test_request_context():
        assert handler(tenant_id=TENANT)[1] == 200
        assert handler(tenant_id=TENANT)[1] == 429
        assert handler(tenant_id=OTHER_TENANT)[1] == 200


@pytest.mark.usefixtures("fake_limiter")
def test_reads_and_writes_are_counted_in_separate_buckets(app: flask.Flask, config_overrides) -> None:
    """Exhausting the write allowance must not stop a caller reading what it already created."""
    config_overrides(STAFFOS_MANAGED_API_RATE_LIMIT_WRITE=1, STAFFOS_MANAGED_API_RATE_LIMIT_READ=10)
    write = public_api.rate_limited(write=True)(lambda **_: ({"ok": True}, 200))
    read = public_api.rate_limited(write=False)(lambda **_: ({"ok": True}, 200))

    with app.test_request_context():
        assert write(tenant_id=TENANT)[1] == 200
        assert write(tenant_id=TENANT)[1] == 429
        assert read(tenant_id=TENANT)[1] == 200


def test_a_limit_of_zero_opens_the_surface_rather_than_closing_it(
    app: flask.Flask, config_overrides, fake_limiter: type[_FakeLimiter]
) -> None:
    """A limiter built with max_attempts=0 refuses everything -- 0 has to mean "no bucket"."""
    config_overrides(STAFFOS_MANAGED_API_RATE_LIMIT_WRITE=0)
    handler = public_api.rate_limited(write=True)(lambda **_: ({"ok": True}, 200))

    with app.test_request_context():
        for _ in range(5):
            assert handler(tenant_id=TENANT)[1] == 200
    assert fake_limiter.seen == []
