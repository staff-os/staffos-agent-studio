"""Tables behind the Managed Agents surface.

These rows are the ledger the design calls for in `docs/staffos/managed-agents-comparison.md`
§5.2: the control plane owns session state, the execution plane (Dify Agent) stays stateless,
and the sandbox plane only ever sees opaque ids.

Two deliberate choices worth stating up front, because both are easy to "fix" into a bug:

**The tables exist whether or not the surface is switched on.** `ext_staffos` imports this
module unconditionally so `Base.metadata` always carries these tables, and the migration runs
on every deployment. A schema that appears and disappears with a feature flag makes
`alembic autogenerate` want to drop it on the next run from a machine where the flag is off.
`STAFFOS_MANAGED_AGENTS_ENABLED` decides whether the endpoints answer, nothing more.

**The event cursor is a per-session integer, not the row id.** Clients page and resume with
`after=<seq>`, and that only works if the ordering is total and gap-free within one session.
A uuidv7 primary key is time-ordered but not dense, and two events written in the same
millisecond have no defined order between them. `ManagedSession.event_seq` is bumped inside the
same transaction that inserts the event, so the sequence is allocated by the database under the
row lock rather than by whoever happened to write last.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum

import sqlalchemy as sa
from sqlalchemy import DateTime, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from models.base import Base, DefaultFieldsMixin
from models.types import AdjustedJSON, EnumText, LongText, StringUUID
from staffos.db_names import staffos_db_name


class ManagedSessionStatus(StrEnum):
    """Lifecycle of one managed session.

    Mirrors the state machine both Claude Managed Agents and Qoder Cloud Agents converged on, so
    an integration written against either reads the same values here. ``ARCHIVED`` is
    deliberately absent: archiving is a timestamp on the row, not a state, for the same reason
    it is in both of those products -- an archived session that was mid-turn still has to report
    what it was doing.
    """

    IDLE = "idle"
    RUNNING = "running"
    RESCHEDULING = "rescheduling"
    TERMINATED = "terminated"


class ManagedSessionStopReason(StrEnum):
    """Why a session stopped producing output and went back to idle.

    Returned on the ``session.status_idle`` event and persisted on the row so a client that
    reconnects after the event aged out can still tell a finished turn from an interrupted one.
    """

    END_TURN = "end_turn"
    MAX_TURNS = "max_turns"
    BUDGET_REACHED = "budget_reached"
    INTERRUPTED = "interrupted"
    ERROR = "error"


class ManagedTurnState(StrEnum):
    """Queue state of one unit of work handed to the execution plane."""

    QUEUED = "queued"
    CLAIMED = "claimed"
    DONE = "done"
    FAILED = "failed"


class ManagedEnvironment(DefaultFieldsMixin, Base):
    """A reusable sandbox template a session can be created against.

    What this buys over the deployment-level sandbox configuration is the thing the fork could
    not do before: two tenants, or two agents in one tenant, wanting different images, different
    preinstalled dependencies and different declared egress -- in one deployment, without an
    operator editing compose between them.

    ``config`` is stored as a structured document rather than a rendered container spec, and
    that is load-bearing in two directions. Rendering happens at sandbox-creation time, so a
    deployment can change how a declaration maps onto a container without rewriting stored rows.
    And the egress declaration in particular must stay structured: §5.6 of the design keeps a
    single shared Squid as the only enforcement point for now, with a per-environment network
    as the upgrade path, and that upgrade only stays cheap if ``allowed_hosts`` is still a list
    of hosts rather than a blob of ACL text somebody rendered once.

    Validation of what may go in here lives in ``environment_spec.py``, not on the column: the
    limits are deployment policy (which images exist, what the global egress set is) and
    policy read at write time is policy an operator can change without a migration.
    """

    __tablename__ = staffos_db_name("managed_environments")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_environment_pkey")),
        # Listing is always tenant-scoped and newest-first; nothing reads environments globally.
        Index(staffos_db_name("managed_environment_tenant_idx"), "tenant_id", "created_at"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(LongText, nullable=True)
    config: Mapped[dict] = mapped_column(AdjustedJSON, nullable=False)
    environment_metadata: Mapped[dict | None] = mapped_column("metadata", AdjustedJSON, nullable=True)
    #: Archived environments stop accepting new sessions but keep answering reads, because
    #: sessions created against them still name them and a dangling reference reads worse than
    #: a row marked retired.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ManagedSession(DefaultFieldsMixin, Base):
    """One long-lived agent session owned by the control plane.

    The session -- not the caller -- owns the conversation. ``last_snapshot`` carries the
    Agenton compositor snapshot that lets the next turn resume wherever the previous one
    stopped, which is what makes a turn re-runnable on a different process after a crash.

    ``agent_config_version_id`` pins the Agent configuration for the whole session. Both
    reference products version their Agent resource and let a session pin a version, for the
    same reason: without it there is no way to roll a configuration change out gradually, and a
    session that outlives an edit silently changes behaviour mid-conversation.

    ``environment_id`` is nullable until the Environment resource lands; a session created
    before then runs on the deployment-level sandbox configuration.
    """

    __tablename__ = staffos_db_name("managed_sessions")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_session_pkey")),
        Index(staffos_db_name("managed_session_tenant_status_idx"), "tenant_id", "status"),
        Index(staffos_db_name("managed_session_tenant_agent_idx"), "tenant_id", "agent_id"),
        Index(staffos_db_name("managed_session_tenant_created_idx"), "tenant_id", "created_at"),
        # Serves the gateway's orphan check, which arrives with a batch of sandbox ids and no
        # tenant. Without this the reverse-confirmation endpoint degrades to a scan once a
        # deployment accumulates sessions.
        Index(staffos_db_name("managed_session_binding_ref_idx"), "backend_binding_ref"),
        Index(staffos_db_name("managed_session_workspace_ref_idx"), "backend_workspace_ref"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    agent_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    agent_config_version_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    agent_config_version_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    environment_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)

    # The execution environment this session owns. ``binding_id`` is the logical participant id
    # this service allocates; the two ``backend_*`` refs are what Dify Agent handed back and are
    # the only values the sandbox plane understands.
    #
    # These are kept here rather than in ``agent_workspace_bindings`` on purpose. That table is
    # keyed by a product scope (``app_id`` plus an owner type) that a managed session does not
    # have -- it belongs to an Agent and an API caller, not to an app's conversation. Writing a
    # synthetic app_id into it to make the shape fit would put rows in upstream's ledger that
    # upstream's own queries would then have to learn to skip.
    #
    # The one thing that ledger was buying us is the gateway's orphan check, so
    # ``controllers/staffos/sandbox_bindings.py`` consults this table as well. Miss that and a
    # managed session's sandbox reads as unknown to the gateway and becomes eligible for
    # reclamation once it has been idle past the threshold.
    binding_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    backend_binding_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    backend_workspace_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)

    status: Mapped[ManagedSessionStatus] = mapped_column(
        EnumText(ManagedSessionStatus, length=32),
        nullable=False,
        default=ManagedSessionStatus.IDLE,
        server_default=ManagedSessionStatus.IDLE.value,
    )
    stop_reason: Mapped[str | None] = mapped_column(String(64), nullable=True)

    title: Mapped[str | None] = mapped_column(String(255), nullable=True)
    session_metadata: Mapped[dict | None] = mapped_column("metadata", AdjustedJSON, nullable=True)
    budget: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)
    usage: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)

    # Bumped under the row lock by every event append; see the module docstring.
    event_seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False, default=0, server_default="0")

    last_snapshot: Mapped[str | None] = mapped_column(LongText, nullable=True)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ManagedSessionEvent(DefaultFieldsMixin, Base):
    """One persisted event in a session's history.

    Append-only. ``seq`` is the public cursor: clients list with ``after=<seq>`` and resume an
    interrupted stream with the same value in ``Last-Event-ID``. ``run_id`` records which
    execution-plane run produced the event so a turn can be traced end to end; it is null for
    events the control plane emits on its own (status transitions, usage snapshots).
    """

    __tablename__ = staffos_db_name("managed_session_events")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_session_event_pkey")),
        Index(staffos_db_name("managed_session_event_cursor_idx"), "session_id", "seq", unique=True),
        Index(staffos_db_name("managed_session_event_run_idx"), "session_id", "run_id"),
    )

    session_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    seq: Mapped[int] = mapped_column(sa.BigInteger, nullable=False)
    run_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    type: Mapped[str] = mapped_column(String(64), nullable=False)
    data: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)


class ManagedSessionTurn(DefaultFieldsMixin, Base):
    """Durable mirror of one queued unit of work.

    The queue itself lives in the task broker; this row is what makes a lost or stuck turn
    diagnosable afterwards, and what lets a sweep re-queue work whose worker died without
    acking. Keeping it separate from the session row matters because a session accumulates many
    turns and only the newest one is interesting to the state machine.

    ``lease_expires_at`` is advisory: the broker owns delivery. What this row owns is the answer
    to "did anybody actually finish this one", which the broker cannot answer after a worker is
    killed mid-run.
    """

    __tablename__ = staffos_db_name("managed_session_turns")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_session_turn_pkey")),
        Index(staffos_db_name("managed_session_turn_session_idx"), "session_id", "created_at"),
        Index(staffos_db_name("managed_session_turn_state_idx"), "state", "lease_expires_at"),
    )

    session_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    state: Mapped[ManagedTurnState] = mapped_column(
        EnumText(ManagedTurnState, length=32),
        nullable=False,
        default=ManagedTurnState.QUEUED,
        server_default=ManagedTurnState.QUEUED.value,
    )
    run_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_owner: Mapped[str | None] = mapped_column(String(255), nullable=True)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    attempt: Mapped[int] = mapped_column(sa.Integer, nullable=False, default=0, server_default="0")
    error: Mapped[str | None] = mapped_column(LongText, nullable=True)


class ManagedToken(DefaultFieldsMixin, Base):
    """A tenant-scoped bearer token for the public Managed Agents API.

    Parallel to upstream's ``api_tokens`` rather than an extension of it, and deliberately so:
    that table is keyed on an app or a dataset and its rows are read by upstream's own auth
    chain. Reusing it would mean either teaching that chain about a third resource type or
    smuggling a tenant-wide grant in under a scoping rule written for app keys. A separate table
    keeps the enterprise grant enterprise-side, where changing it cannot change what an upstream
    key can reach.

    **Only the hash is stored.** The plaintext is returned once, at creation, and is
    unrecoverable afterwards -- a leaked database dump then costs a rotation rather than every
    tenant's API access. The hash is a bare SHA-256, not a password KDF, and that is correct
    here for a reason that does not hold for passwords: the secret is 256 bits of CSPRNG output,
    so there is no guessable input to slow an attacker down over. A per-row salted KDF would
    also make lookup impossible -- authentication has to find the row *from* the token, which
    needs one indexed equality, not a scan with a verify per row.

    ``expires_at`` and ``revoked_at`` are separate columns because they answer different
    questions after the fact: one token stopped working because nobody renewed it, the other
    because somebody decided it had to stop. Collapsing them loses the distinction exactly when
    an incident review needs it.
    """

    __tablename__ = staffos_db_name("managed_tokens")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_token_pkey")),
        # Authentication looks a token up by hash on every request, so this index is the hot
        # path. Unique because two rows with one hash would make "which grant is this" ambiguous
        # at exactly the moment it matters.
        Index(staffos_db_name("managed_token_hash_idx"), "token_hash", unique=True),
        Index(staffos_db_name("managed_token_tenant_idx"), "tenant_id", "created_at"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    #: The leading characters of the plaintext, kept so a listing can say which token a row is.
    #: Short enough to be useless on its own; long enough to tell two tokens apart in a UI.
    token_prefix: Mapped[str] = mapped_column(String(32), nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    #: Who minted it. Nullable because a token outlives the account that created it, and losing
    #: the token when an employee leaves would be a worse failure than losing the attribution.
    created_by: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    #: Stamped lazily -- see ``token_service.TOUCH_INTERVAL_SECONDS`` for why not on every call.
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)


class ManagedTrigger(DefaultFieldsMixin, Base):
    """A cron expression that starts a managed session.

    The point of a hosted session is that it outlives the request that made it; the point of this
    is that there need not have been a request at all. It reuses the fork's existing scheduling
    vocabulary -- a 5-field cron expression plus an IANA timezone, evaluated by
    ``libs.schedule_utils.calculate_next_run_at`` -- rather than inventing a second one, so an
    operator who can read a workflow schedule can read this.

    It does *not* reuse ``workflow_schedule_plans``. That table is keyed ``(app_id, node_id)``
    with a unique constraint, and its poller dispatches workflow runs; filing a session trigger
    there would mean putting a session id in a column named ``app_id`` and teaching an upstream
    poller about a target it was not written for. The infrastructure is shared, the table is not.

    **Every firing creates a new session.** A session is the unit of conversation *and* of
    budget: appending to one forever would grow a context nobody trimmed and spend one budget
    across months, and the run that finally hit the cap would be the one that stopped -- not for
    anything it did. Separate sessions also make "what did last Tuesday's run do" a question with
    an answer.

    ``next_run_at`` doubles as the claim: the poller advances it before starting any work, so a
    crash costs one missed firing rather than a loop of them.
    """

    __tablename__ = staffos_db_name("managed_triggers")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_trigger_pkey")),
        # The poller's only query: due triggers, most overdue first. Partial on nothing, because
        # SQLite (which the unit tests run on) has no partial-index support worth relying on.
        Index(staffos_db_name("managed_trigger_due_idx"), "next_run_at"),
        Index(staffos_db_name("managed_trigger_tenant_idx"), "tenant_id", "created_at"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    agent_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    agent_config_version_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    environment_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    cron_expression: Mapped[str] = mapped_column(String(255), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False, default="UTC", server_default="UTC")
    #: The events the new session starts with -- normally one ``user.message``. Stored rather
    #: than rendered so that what fires next month is what somebody wrote and reviewed.
    events: Mapped[list] = mapped_column(AdjustedJSON, nullable=False)
    budget: Mapped[dict | None] = mapped_column(AdjustedJSON, nullable=True)
    session_metadata: Mapped[dict | None] = mapped_column("metadata", AdjustedJSON, nullable=True)
    #: Null means disabled. Storing the switch *in* the due time means a disabled trigger cannot
    #: be picked up by the poller no matter what else is wrong, and re-enabling recomputes from
    #: now rather than firing every occurrence that passed while it was off.
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_session_id: Mapped[str | None] = mapped_column(StringUUID, nullable=True)
    last_error: Mapped[str | None] = mapped_column(LongText, nullable=True)


class ManagedWebhook(DefaultFieldsMixin, Base):
    """Where to tell somebody that a session changed state.

    A notification, not a transport. The payload names the session and the event's cursor, and
    the event ledger stays the system of record: a receiver that missed a delivery reads
    ``GET .../events?after=<seq-1>`` and loses nothing. Building at-least-once delivery with a
    per-endpoint outbox would be the wrong place to spend the reliability -- the ledger already
    is one, and it is the one the API exposes.

    ``secret`` is the HMAC key, returned once at creation like a token and stored for signing
    afterwards. Unlike a token it cannot be a digest: signing needs the key itself. That is why
    minting one is an admin action and why these live on the console surface only -- a public-API
    caller could otherwise use its token to point a signed feed at an endpoint of its choosing.
    """

    __tablename__ = staffos_db_name("managed_webhooks")
    __table_args__ = (
        sa.PrimaryKeyConstraint("id", name=staffos_db_name("managed_webhook_pkey")),
        Index(staffos_db_name("managed_webhook_tenant_idx"), "tenant_id", "created_at"),
    )

    tenant_id: Mapped[str] = mapped_column(StringUUID, nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    url: Mapped[str] = mapped_column(String(2048), nullable=False)
    secret: Mapped[str] = mapped_column(String(128), nullable=False)
    #: Which event types to send. Empty means every type this surface delivers -- see
    #: ``webhooks.DELIVERABLE_EVENTS``; a subscription to a type not on that list would look like
    #: a filter that simply never matches.
    event_types: Mapped[list | None] = mapped_column(AdjustedJSON, nullable=True)
    enabled: Mapped[bool] = mapped_column(sa.Boolean, nullable=False, default=True, server_default=sa.text("true"))
    last_delivered_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    last_status: Mapped[int | None] = mapped_column(sa.Integer, nullable=True)
    last_error: Mapped[str | None] = mapped_column(LongText, nullable=True)


__all__ = [
    "ManagedEnvironment",
    "ManagedSession",
    "ManagedSessionEvent",
    "ManagedSessionStatus",
    "ManagedSessionStopReason",
    "ManagedSessionTurn",
    "ManagedToken",
    "ManagedTrigger",
    "ManagedTurnState",
    "ManagedWebhook",
]
