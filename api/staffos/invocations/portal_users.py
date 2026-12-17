"""Writing down which portal user a web app visitor was; see ``models.EndUserIdentity``.

Called by the web app gate after it has verified the portal session, for the end users named by
the passports the request carries. That is every request a web app makes, so the write is kept off
the hot path: once the database has it, Redis remembers for an hour that this end user was put
down as this person, and only a change of person, or the first sighting, reaches the database
again. Without Redis it writes every time -- correct, just slower.

Never lets a failure reach the request: the visitor is let in whether or not the note was taken.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterable

import sqlalchemy as sa

from core.db.session_factory import get_session_maker
from extensions.ext_redis import redis_client
from libs.datetime_utils import naive_utc_now
from models.model import EndUser

from .models import EndUserIdentity

logger = logging.getLogger(__name__)

SEEN_SECONDS = 3600
_SEEN_PREFIX = "staffos:invocations:end-user:"


def _seen_key(end_user_id: str, external_user_id: str) -> str:
    return _SEEN_PREFIX + hashlib.sha256(f"{end_user_id}\0{external_user_id}".encode()).hexdigest()


def _already_noted(end_user_id: str, external_user_id: str) -> bool:
    try:
        return bool(redis_client.exists(_seen_key(end_user_id, external_user_id)))
    except Exception:
        return False


def _mark_noted(end_user_ids: Iterable[str], external_user_id: str) -> None:
    try:
        for end_user_id in end_user_ids:
            redis_client.set(_seen_key(end_user_id, external_user_id), "1", ex=SEEN_SECONDS)
    except Exception:
        logger.debug("could not mark end users as noted", exc_info=True)


def remember(end_user_ids: Iterable[str], *, external_user_id: str, display_name: str) -> None:
    """Put these end users down as this portal user. Best effort; never raises."""
    pending = [eid for eid in dict.fromkeys(end_user_ids) if eid and not _already_noted(eid, external_user_id)]
    if not pending:
        return
    try:
        with get_session_maker()() as session:
            tenants = dict(
                session.execute(sa.select(EndUser.id, EndUser.tenant_id).where(EndUser.id.in_(pending))).tuples().all()
            )
            rows = {
                row.end_user_id: row
                for row in session.scalars(
                    sa.select(EndUserIdentity).where(EndUserIdentity.end_user_id.in_(list(tenants)))
                )
            }
            for end_user_id, tenant_id in tenants.items():
                row = rows.get(end_user_id)
                if row is None:
                    session.add(
                        EndUserIdentity(
                            tenant_id=tenant_id,
                            end_user_id=end_user_id,
                            external_user_id=external_user_id[:32],
                            display_name=display_name[:255],
                        )
                    )
                else:
                    row.external_user_id = external_user_id[:32]
                    row.display_name = display_name[:255]
                    row.updated_at = naive_utc_now()
            session.commit()
        # Only once it is in the database, so a failed write is tried again on the next request.
        _mark_noted(pending, external_user_id)
    except Exception:
        # Two requests of the same visitor racing to insert the first row is the expected case;
        # the loser's note is the winner's note. Anything else is logged and dropped.
        logger.warning("could not note the portal user behind web app end users %s", pending, exc_info=True)
