"""Environment lifecycle: create, read, update, retire.

Small on purpose. Everything that decides whether a declaration is acceptable lives in
``environment_spec.py``; this module owns storage, tenancy and the two rules that are about the
resource rather than the declaration:

**An update re-validates the whole spec, not the delta.** Deployment policy moves -- an image
gets de-registered, the egress set is tightened -- and an update that only checked what changed
would let an environment carry a value the deployment stopped honouring, because nobody touched
that field. Re-validating means the first write after a policy change is where it surfaces.

**Retiring is a timestamp, not a delete.** Sessions name the environment they ran on, and that
reference has to keep resolving for as long as the sessions do. A retired environment answers
reads and refuses new sessions, which is the difference between "this is no longer offered" and
a dangling id nobody can explain.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from libs.datetime_utils import naive_utc_now
from libs.uuid_utils import uuidv7

from .environment_spec import EnvironmentSpec, EnvironmentSpecError, parse_spec, validate_against_deployment
from .errors import (
    EgressHostNotAllowedError,
    EnvironmentNotFoundError,
    ImageNotAllowedError,
    InvalidEnvironmentError,
    ManagedAgentsError,
)
from .models import ManagedEnvironment

logger = logging.getLogger(__name__)

#: Maps a spec rejection onto the wire error clients branch on. Kept as data rather than a
#: chain of ``except`` clauses so that adding a policy check means adding a reason, not
#: threading a new exception type through two layers.
_SPEC_ERRORS: dict[str, type[ManagedAgentsError]] = {
    "host_not_allowed": EgressHostNotAllowedError,
    "image_not_allowed": ImageNotAllowedError,
    "invalid_environment": InvalidEnvironmentError,
}


def _validated(raw: dict | None) -> EnvironmentSpec:
    try:
        return validate_against_deployment(parse_spec(raw))
    except EnvironmentSpecError as exc:
        raise _SPEC_ERRORS.get(exc.reason, InvalidEnvironmentError)(exc.message) from exc


class ManagedEnvironmentService:
    """Create, read and retire environments. Callers own the transaction."""

    @classmethod
    def create(
        cls,
        *,
        session: Session,
        tenant_id: str,
        name: str,
        config: dict | None = None,
        description: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ManagedEnvironment:
        spec = _validated(config)
        environment = ManagedEnvironment(
            id=str(uuidv7()),
            tenant_id=tenant_id,
            name=name,
            description=description,
            # Stored as the validated document rather than the caller's: defaults are filled in
            # and hosts are normalised, so what a later read returns is what will actually be
            # rendered into a sandbox, not what somebody happened to type.
            config=spec.model_dump(mode="json"),
            environment_metadata=metadata or None,
        )
        session.add(environment)
        session.flush()
        return environment

    @classmethod
    def get(cls, *, session: Session, tenant_id: str, environment_id: str) -> ManagedEnvironment:
        environment = session.scalar(
            select(ManagedEnvironment).where(
                ManagedEnvironment.id == environment_id,
                ManagedEnvironment.tenant_id == tenant_id,
            )
        )
        if environment is None:
            raise EnvironmentNotFoundError("environment not found")
        return environment

    @classmethod
    def get_for_session(cls, *, session: Session, tenant_id: str, environment_id: str) -> ManagedEnvironment:
        """Resolve an environment a new session wants to run on.

        Separate from ``get`` because retirement means different things to the two callers: a
        read of a retired environment is fine and necessary, starting new work on one is the
        thing retiring it was meant to stop.
        """
        environment = cls.get(session=session, tenant_id=tenant_id, environment_id=environment_id)
        if environment.archived_at is not None:
            raise EnvironmentNotFoundError("environment is archived and accepts no new sessions")
        return environment

    @classmethod
    def list(
        cls,
        *,
        session: Session,
        tenant_id: str,
        include_archived: bool = False,
        after: str | None = None,
        limit: int = 20,
    ) -> list[ManagedEnvironment]:
        query = select(ManagedEnvironment).where(ManagedEnvironment.tenant_id == tenant_id)
        if not include_archived:
            query = query.where(ManagedEnvironment.archived_at.is_(None))
        if after:
            query = query.where(ManagedEnvironment.id < after)
        # id is uuidv7, so ordering by it is ordering by creation time -- the same cursor scheme
        # the session listing uses, for the same reason: an offset skips rows created mid-page.
        query = query.order_by(ManagedEnvironment.id.desc()).limit(limit)
        return list(session.scalars(query).all())

    @classmethod
    def update(
        cls,
        *,
        session: Session,
        tenant_id: str,
        environment_id: str,
        name: str | None = None,
        description: str | None = None,
        config: dict | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> ManagedEnvironment:
        """Apply a partial update, re-validating the resulting spec in full.

        The new config replaces the old one rather than merging into it. A merge would make
        "remove this field" unexpressible, and the fields here are a description of one
        environment, not an accumulation.
        """
        environment = cls.get(session=session, tenant_id=tenant_id, environment_id=environment_id)
        if config is not None:
            environment.config = _validated(config).model_dump(mode="json")
        if name is not None:
            environment.name = name
        if description is not None:
            environment.description = description
        if metadata is not None:
            environment.environment_metadata = metadata
        return environment

    @classmethod
    def archive(cls, *, session: Session, tenant_id: str, environment_id: str) -> ManagedEnvironment:
        """Stop offering this environment. Running sessions are untouched.

        Deliberately not a check for live sessions: an operator retiring an environment is
        usually doing it *because* something is wrong with it, and refusing until the last
        session drains would make that impossible exactly when it matters. What retirement
        promises is that no new session starts on it.
        """
        environment = cls.get(session=session, tenant_id=tenant_id, environment_id=environment_id)
        if environment.archived_at is None:
            environment.archived_at = naive_utc_now()
        return environment


__all__ = ["ManagedEnvironmentService"]
