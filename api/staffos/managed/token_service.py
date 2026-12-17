"""Minting and checking the tenant-scoped tokens the public API authenticates with.

The shape is the one both reference products settled on -- an opaque bearer string, sent in
``Authorization``, scoped to an organisation rather than a user session -- because it is the
shape an integration can hold: no refresh, no cookie, nothing that expires while a scheduled job
is halfway through a long turn.

Three properties are worth stating, because each one is a decision rather than a default:

**The plaintext exists for the length of one response.** ``mint`` returns it, the caller shows
it once, and nothing can produce it again. See ``ManagedToken`` for why a bare SHA-256 is the
right digest for a 256-bit random secret and why a salted KDF would be actively worse here.

**Authentication answers one question: which tenant.** There are no per-token scopes yet, and
inventing an unenforced ``scopes`` column now would be worse than not having one -- a field that
looks like a permission but grants everything is how a caller ends up believing a read-only
token is read-only. Scopes go in when something checks them.

**Usage is stamped lazily.** A write per authenticated request would make ``last_used_at`` the
busiest row in the table under exactly the load the rate limit exists to permit. The column
answers "is this token still in use", and to a week-long retention question a minute of staleness
is invisible.
"""

from __future__ import annotations

import hashlib
import secrets
from collections.abc import Sequence
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now

from .errors import InvalidTokenError, TokenNotFoundError
from .models import ManagedToken

#: Leading marker on every token. Secret scanners key off fixed prefixes, so a token pasted into
#: a commit or a support ticket is recognisable as a credential without anyone having to know
#: what this deployment calls its API.
TOKEN_PREFIX = "sfsk-"

#: 32 bytes of CSPRNG output, urlsafe-encoded to 43 characters. Not a round number of characters,
#: which is fine -- the entropy is the point and truncating to a prettier length would cost some.
_SECRET_BYTES = 32

#: How much of the plaintext a listing may show. Long enough to tell two tokens apart, short
#: enough that the visible part is not worth attacking: the remaining ~200 bits are still random.
PREFIX_DISPLAY_LENGTH = 12

#: How stale ``last_used_at`` is allowed to get. See the module docstring.
TOUCH_INTERVAL_SECONDS = 60


def hash_token(plaintext: str) -> str:
    return hashlib.sha256(plaintext.encode("utf-8")).hexdigest()


def mint(
    session: Session,
    *,
    tenant_id: str,
    name: str,
    created_by: str | None = None,
    expires_in_days: int | None = None,
) -> tuple[ManagedToken, str]:
    """Create a token row and return it alongside the plaintext, which is returned only here.

    ``expires_in_days`` of ``None`` means the token does not expire. That is the default on
    purpose: an expiry nobody renews stops a scheduled integration at an hour nobody is watching,
    and a deployment that wants mandatory rotation can set one per token rather than having every
    caller discover the policy by outage.
    """
    plaintext = TOKEN_PREFIX + secrets.token_urlsafe(_SECRET_BYTES)
    expires_at = naive_utc_now() + timedelta(days=expires_in_days) if expires_in_days else None

    token = ManagedToken(
        tenant_id=tenant_id,
        name=name,
        token_prefix=plaintext[:PREFIX_DISPLAY_LENGTH],
        token_hash=hash_token(plaintext),
        created_by=created_by,
        expires_at=expires_at,
    )
    session.add(token)
    session.flush()
    return token, plaintext


def authenticate(session: Session, plaintext: str, *, now: datetime | None = None) -> ManagedToken:
    """Resolve a presented token to its row, or raise.

    Every rejection raises the same error with the same message. Distinguishing "no such token"
    from "revoked" from "expired" in the response would let an unauthenticated caller probe which
    of its guesses correspond to real rows; the distinction is recorded on the row for whoever
    is investigating, which is where it is actually useful.
    """
    moment = now or naive_utc_now()
    candidate = (plaintext or "").strip()
    if not candidate:
        raise InvalidTokenError("a bearer token is required")

    token = session.scalar(sa.select(ManagedToken).where(ManagedToken.token_hash == hash_token(candidate)))
    if token is None or token.revoked_at is not None:
        raise InvalidTokenError("the token is not valid")
    if token.expires_at is not None and token.expires_at <= moment:
        raise InvalidTokenError("the token is not valid")
    return token


def touch(session: Session, token: ManagedToken, *, now: datetime | None = None) -> None:
    """Record that the token was used, at most once per ``TOUCH_INTERVAL_SECONDS``."""
    moment = now or naive_utc_now()
    if token.last_used_at is not None and (moment - token.last_used_at).total_seconds() < TOUCH_INTERVAL_SECONDS:
        return
    session.execute(sa.update(ManagedToken).where(ManagedToken.id == token.id).values(last_used_at=moment))


def list_tokens(session: Session, *, tenant_id: str, include_revoked: bool = False) -> Sequence[ManagedToken]:
    query = sa.select(ManagedToken).where(ManagedToken.tenant_id == tenant_id)
    if not include_revoked:
        query = query.where(ManagedToken.revoked_at.is_(None))
    return session.scalars(query.order_by(ManagedToken.created_at.desc())).all()


def revoke(session: Session, *, tenant_id: str, token_id: str) -> ManagedToken:
    """Stop a token working. Revoking an already-revoked token keeps the original timestamp.

    The row survives revocation rather than being deleted: "this token was used until Tuesday and
    then someone turned it off" is the sentence an incident review needs, and a deleted row
    cannot say it.
    """
    token = session.scalar(
        sa.select(ManagedToken).where(ManagedToken.id == token_id, ManagedToken.tenant_id == tenant_id)
    )
    if token is None:
        raise TokenNotFoundError(f"no token {token_id}")
    if token.revoked_at is None:
        token.revoked_at = naive_utc_now()
        session.flush()
    return token


__all__ = [
    "PREFIX_DISPLAY_LENGTH",
    "TOKEN_PREFIX",
    "TOUCH_INTERVAL_SECONDS",
    "authenticate",
    "hash_token",
    "list_tokens",
    "mint",
    "revoke",
    "touch",
]
