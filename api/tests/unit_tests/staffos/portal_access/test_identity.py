"""The identity cache: one gateway call per session per TTL, and nothing cached that failed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from flask import Flask

from staffos.portal_access import IDENTITY_TTL_SECONDS
from staffos.portal_access import identity as identities
from staffos.portal_access.gateway import GatewayRejectedError, GatewayUnavailableError
from staffos.portal_access.identity import (
    MAX_SESSION_CANDIDATES,
    GatewayCredentials,
    VerifiedIdentity,
    candidates_from,
    credentials_from,
)
from tests.unit_tests.staffos.portal_access.support import FakeRedis, make_identity


class CountingClient:
    def __init__(self, identity: VerifiedIdentity | Exception) -> None:
        self.answer = identity
        self.calls = 0

    def verify(self, *_: str) -> VerifiedIdentity:
        self.calls += 1
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


CREDS = GatewayCredentials("session-1", "UA/1")


def test_the_second_request_is_served_from_cache(fake_redis: FakeRedis):
    client = CountingClient(make_identity())
    first, first_fresh = identities.resolve(CREDS, client)  # type: ignore[arg-type]
    second, second_fresh = identities.resolve(CREDS, client)  # type: ignore[arg-type]

    assert client.calls == 1
    assert (first_fresh, second_fresh) == (True, False)
    assert second.external_user_id == first.external_user_id
    assert second.org_ancestor_ids == first.org_ancestor_ids
    assert set(fake_redis.ttls.values()) == {IDENTITY_TTL_SECONDS}


def test_the_session_itself_is_never_stored(fake_redis: FakeRedis):
    identities.resolve(CREDS, CountingClient(make_identity()))  # type: ignore[arg-type]
    assert not any("session-1" in key or "session-1" in str(value) for key, value in fake_redis.values.items())


@pytest.mark.usefixtures("fake_redis")
def test_staffos_session_cache_is_shared_for_the_same_sid():
    client = CountingClient(make_identity())
    identities.resolve(CREDS, client)  # type: ignore[arg-type]
    identities.resolve(GatewayCredentials("session-1", "UA/2"), client)  # type: ignore[arg-type]
    assert client.calls == 1


def test_a_refusal_is_not_cached(fake_redis: FakeRedis):
    client = CountingClient(GatewayRejectedError("no"))
    for _ in range(2):
        with pytest.raises(GatewayRejectedError):
            identities.resolve(CREDS, client)  # type: ignore[arg-type]
    assert client.calls == 2
    assert fake_redis.values == {}


@pytest.mark.usefixtures("fake_redis")
def test_an_entry_past_the_account_expiry_is_not_served():
    expired = VerifiedIdentity(
        external_user_id="1001",
        user_name="zhangsan",
        display_name="张三",
        org_ids=frozenset(),
        org_styles=frozenset(),
        function_codes=frozenset(),
        expires_at=datetime.now(UTC) - timedelta(seconds=1),
    )
    identities.store(CREDS, expired)
    client = CountingClient(make_identity())
    _, fresh = identities.resolve(CREDS, client)  # type: ignore[arg-type]
    assert fresh is True
    assert client.calls == 1


def test_an_unreadable_entry_is_replaced(fake_redis: FakeRedis):
    fake_redis.values[identities._cache_key(CREDS)] = b"not json"
    client = CountingClient(make_identity())
    identities.resolve(CREDS, client)  # type: ignore[arg-type]
    assert client.calls == 1


class TestCredentials:
    def _request(self, **headers: str):
        app = Flask(__name__)
        return app.test_request_context("/", headers=headers)

    def test_staffos_cookie_is_required_and_user_agent_is_optional(self):
        with self._request(Cookie="STAFFOS_SID=abc", **{"User-Agent": "UA"}) as ctx:
            assert credentials_from(ctx.request) == GatewayCredentials("abc", "UA")
        with self._request(Cookie="STAFFOS_SID=abc") as ctx:
            assert credentials_from(ctx.request) == GatewayCredentials("abc", "")
        with self._request(**{"User-Agent": "UA"}) as ctx:
            assert credentials_from(ctx.request) is None

    def test_values_that_could_split_a_header_are_refused(self):
        with self._request(Cookie="STAFFOS_SID=aéb", **{"User-Agent": "UA"}) as ctx:
            assert credentials_from(ctx.request) is None

    def test_every_session_the_browser_sent_is_a_candidate_in_order(self):
        cookie = "STAFFOS_SID=dead; other=x; STAFFOS_SID=live; STAFFOS_SID=dead; STAFFOS_SID=aéb"
        with self._request(Cookie=cookie, **{"User-Agent": "UA"}) as ctx:
            assert candidates_from(ctx.request) == [GatewayCredentials("dead", "UA"), GatewayCredentials("live", "UA")]
            assert credentials_from(ctx.request) == GatewayCredentials("dead", "UA")

    def test_candidates_are_bounded(self):
        cookie = "; ".join(f"STAFFOS_SID=s{i}" for i in range(MAX_SESSION_CANDIDATES + 3))
        with self._request(Cookie=cookie, **{"User-Agent": "UA"}) as ctx:
            assert len(candidates_from(ctx.request)) == MAX_SESSION_CANDIDATES

    def test_the_session_the_guard_settled_on_is_the_one_acted_as(self):
        with self._request(Cookie="STAFFOS_SID=dead; STAFFOS_SID=live", **{"User-Agent": "UA"}) as ctx:
            identities.remember_for_request(make_identity(), GatewayCredentials("live", "UA"))
            assert credentials_from(ctx.request) == GatewayCredentials("live", "UA")


class SessionClient:
    """A gateway that knows some sessions, each as one person; every other session is refused."""

    def __init__(self, live: dict[str, VerifiedIdentity] | Exception) -> None:
        self.live = live
        self.asked: list[str] = []

    def verify(self, session_id: str, _user_agent: str) -> VerifiedIdentity:
        self.asked.append(session_id)
        if isinstance(self.live, Exception):
            raise self.live
        if session_id not in self.live:
            raise GatewayRejectedError("no gateway session")
        return self.live[session_id]


DEAD = GatewayCredentials("dead", "UA/1")
LIVE = GatewayCredentials("live", "UA/1")


@pytest.mark.usefixtures("fake_redis")
class TestSeveralSessions:
    """A browser holding a dead SESSION cookie in front of the live one, as browsers send them."""

    def test_the_live_session_behind_a_dead_one_is_found(self):
        client = SessionClient({"live": make_identity("1001")})
        credentials, identity, fresh = identities.resolve_any([DEAD, LIVE], client, "1001")  # type: ignore[arg-type]
        assert (credentials, identity.external_user_id, fresh) == (LIVE, "1001", True)

    def test_once_cached_the_dead_session_costs_no_gateway_call(self):
        client = SessionClient({"live": make_identity("1001")})
        identities.resolve_any([DEAD, LIVE], client, "1001")  # type: ignore[arg-type]
        client.asked.clear()
        credentials, _, fresh = identities.resolve_any([DEAD, LIVE], client, "1001")  # type: ignore[arg-type]
        assert (credentials, fresh, client.asked) == (LIVE, False, [])

    def test_the_linked_persons_session_wins_over_somebody_elses(self):
        client = SessionClient({"dead": make_identity("2002"), "live": make_identity("1001")})
        credentials, identity, _ = identities.resolve_any([DEAD, LIVE], client, "1001")  # type: ignore[arg-type]
        assert (credentials, identity.external_user_id) == (LIVE, "1001")

    def test_only_somebody_elses_session_is_returned_for_the_caller_to_refuse(self):
        client = SessionClient({"live": make_identity("2002")})
        _, identity, _ = identities.resolve_any([DEAD, LIVE], client, "1001")  # type: ignore[arg-type]
        assert identity.external_user_id == "2002"

    def test_every_session_refused_is_a_refusal(self):
        client = SessionClient({})
        with pytest.raises(GatewayRejectedError):
            identities.resolve_any([DEAD, LIVE], client, None)  # type: ignore[arg-type]
        assert client.asked == ["dead", "live"]

    def test_an_unreachable_gateway_is_not_tried_again(self):
        client = SessionClient(GatewayUnavailableError("down"))
        with pytest.raises(GatewayUnavailableError):
            identities.resolve_any([DEAD, LIVE], client, None)  # type: ignore[arg-type]
        assert client.asked == ["dead"]

    def test_signing_in_takes_the_first_session_the_gateway_vouches_for(self, fake_redis: FakeRedis):
        client = SessionClient({"live": make_identity("1001")})
        credentials, identity = identities.verify_any([DEAD, LIVE], client)  # type: ignore[arg-type]
        assert (credentials, identity.external_user_id, client.asked) == (LIVE, "1001", ["dead", "live"])
        assert fake_redis.values == {}
