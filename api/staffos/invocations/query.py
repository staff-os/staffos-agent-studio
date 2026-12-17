"""Reading every run of every app back as one list: the console's pages and the CSV export.

Upstream keeps a run in one of three places, depending on what ran it:

* **messages** -- every turn of a chat-type app (chat, completion, agent, advanced-chat). An
  advanced-chat turn also has a workflow run; the message is the row, and the run lends it its
  status, duration and tokens, so the turn is listed once.
* **workflow runs** -- a workflow-type app has no messages, only runs (``type = 'workflow'``;
  pipelines and snippets are not apps people call). How it was called is in ``triggered_from``,
  and for a published-app run, in its app log's ``created_from``.
* **managed turns** -- a Managed Agents turn runs on the agent backend and leaves neither; its turn
  row (``staffos/managed``) is all there is, without tokens.

They are read as one ``UNION ALL`` with the same columns, so filtering, ordering and paging happen
in the database. Where it came from and how it ended are normalised to one vocabulary
(``SOURCES``, ``STATUSES``) so the page does not need to know which table a row came from.

**Evaluation runs are not listed.** Upstream's Evaluation runs a workflow-type app under test
through the service API, so those runs look like API calls; they are recognised by the evaluation
row that points at them (``evaluation_run_items.workflow_run_id``) and left out. An Agent under
evaluation is called on the agent backend directly and leaves no message, so it needs no filter.

**Who.** A console account by name; a web app visitor by the portal user the web app gate saw
behind it (``portal_users``), or else by what upstream knows -- an anonymous session; a managed
turn by its session. Names are looked up per page, after the rows are chosen.

Without dates the list covers the last ``DEFAULT_DAYS`` days: runs pile up far faster than audit
records, and "everything since the platform went up" is a query nobody means to start by default.
"""

from __future__ import annotations

import csv
import io
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.orm import Session, aliased

from core.db.session_factory import get_session_maker
from libs.datetime_utils import naive_utc_now
from models.account import Account
from models.agent import Agent
from models.evaluation import EvaluationRunItem
from models.model import App, EndUser, Message
from models.workflow import WorkflowAppLog, WorkflowRun
from staffos.managed.models import ManagedSession, ManagedSessionTurn

from .models import EndUserIdentity

MAX_PAGE_SIZE = 100
MAX_EXPORT_ROWS = 50_000
DEFAULT_DAYS = 30
ERROR_PREVIEW = 300

SOURCES = ("webapp", "api", "explore", "debug", "trigger", "managed", "other")
STATUSES = ("succeeded", "failed", "stopped", "running")

CSV_COLUMNS = (
    "time_utc",
    "app_name",
    "app_mode",
    "source",
    "status",
    "elapsed_seconds",
    "tokens",
    "operator_kind",
    "operator_name",
    "operator_detail",
    "kind",
    "run_id",
    "app_id",
    "error",
)


@dataclass(frozen=True)
class Filters:
    # Matches the app name, or the operator: console name or email, portal name, or portal id exactly.
    keyword: str = ""
    app_id: str = ""
    source: str = ""
    status: str = ""
    since: datetime | None = None
    until: datetime | None = None


def _instant(value: str | None) -> datetime | None:
    if not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone(UTC).replace(tzinfo=None)
    return parsed


def parse_filters(args: Mapping[str, str]) -> Filters:
    """The query string as filters. Raises ``ValueError`` for a malformed one."""
    source = args.get("source") or ""
    if source and source not in SOURCES:
        raise ValueError(f"source must be one of {', '.join(SOURCES)}")
    status = args.get("status") or ""
    if status and status not in STATUSES:
        raise ValueError(f"status must be one of {', '.join(STATUSES)}")
    return Filters(
        keyword=(args.get("keyword") or "").strip()[:128],
        app_id=(args.get("app_id") or "").strip()[:64],
        source=source,
        status=status,
        since=_instant(args.get("since")),
        until=_instant(args.get("until")),
    )


# -- the three sources ------------------------------------------------------------------------


def _text(value: str):
    return sa.literal(value, type_=sa.String)


def _run_status(column):
    return sa.case(
        (column.in_(("succeeded", "partial-succeeded")), _text("succeeded")),
        (column == "failed", _text("failed")),
        (column == "stopped", _text("stopped")),
        else_=_text("running"),
    )


def _messages(tenant_id: str):
    run = aliased(WorkflowRun)
    source = sa.case(
        (Message.invoke_from == "web-app", _text("webapp")),
        (Message.invoke_from.in_(("service-api", "openapi")), _text("api")),
        (Message.invoke_from == "explore", _text("explore")),
        (Message.invoke_from == "debugger", _text("debug")),
        (Message.invoke_from == "trigger", _text("trigger")),
        # Older rows have no invoke_from: the console is the debugger, the rest came in by API.
        (sa.and_(Message.invoke_from.is_(None), Message.from_source == "console"), _text("debug")),
        (Message.invoke_from.is_(None), _text("api")),
        else_=_text("other"),
    )
    status = sa.case(
        (run.id.is_not(None), _run_status(run.status)),
        (Message.status == "error", _text("failed")),
        (Message.status == "paused", _text("running")),
        else_=_text("succeeded"),
    )
    return (
        sa.select(
            Message.id.label("id"),
            _text("message").label("kind"),
            Message.created_at.label("created_at"),
            Message.app_id.label("app_id"),
            App.name.label("app_name"),
            App.mode.label("app_mode"),
            source.label("source"),
            status.label("status"),
            sa.func.coalesce(run.elapsed_time, Message.provider_response_latency).label("elapsed"),
            sa.cast(sa.null(), sa.DateTime).label("finished_at"),
            sa.cast(
                sa.func.coalesce(run.total_tokens, Message.message_tokens + Message.answer_tokens), sa.BigInteger
            ).label("tokens"),
            sa.case((Message.from_account_id.is_not(None), _text("account")), else_=_text("end_user")).label(
                "actor_kind"
            ),
            sa.func.coalesce(Message.from_account_id, Message.from_end_user_id).label("actor_id"),
            sa.func.substr(sa.func.coalesce(run.error, Message.error), 1, ERROR_PREVIEW).label("error"),
        )
        .select_from(Message)
        .join(App, App.id == Message.app_id)
        .outerjoin(run, run.id == Message.workflow_run_id)
        .where(App.tenant_id == tenant_id)
    )


def _workflow_runs(tenant_id: str):
    source = sa.case(
        (WorkflowRun.triggered_from == "debugging", _text("debug")),
        (WorkflowRun.triggered_from.in_(("schedule", "webhook", "plugin")), _text("trigger")),
        (WorkflowAppLog.created_from == "web-app", _text("webapp")),
        (WorkflowAppLog.created_from == "installed-app", _text("explore")),
        (WorkflowRun.triggered_from == "app-run", _text("api")),
        else_=_text("other"),
    )
    return (
        sa.select(
            WorkflowRun.id.label("id"),
            _text("workflow_run").label("kind"),
            WorkflowRun.created_at.label("created_at"),
            WorkflowRun.app_id.label("app_id"),
            App.name.label("app_name"),
            App.mode.label("app_mode"),
            source.label("source"),
            _run_status(WorkflowRun.status).label("status"),
            WorkflowRun.elapsed_time.label("elapsed"),
            sa.cast(sa.null(), sa.DateTime).label("finished_at"),
            sa.cast(WorkflowRun.total_tokens, sa.BigInteger).label("tokens"),
            sa.case((WorkflowRun.created_by_role == "account", _text("account")), else_=_text("end_user")).label(
                "actor_kind"
            ),
            WorkflowRun.created_by.label("actor_id"),
            sa.func.substr(WorkflowRun.error, 1, ERROR_PREVIEW).label("error"),
        )
        .select_from(WorkflowRun)
        .join(App, App.id == WorkflowRun.app_id)
        .outerjoin(WorkflowAppLog, WorkflowAppLog.workflow_run_id == WorkflowRun.id)
        .where(
            WorkflowRun.tenant_id == tenant_id,
            WorkflowRun.type == "workflow",
            # An evaluation's runs of the app under test are not calls to it; see the module docstring.
            ~sa.exists().where(EvaluationRunItem.workflow_run_id == WorkflowRun.id),
        )
    )


def _managed_turns(tenant_id: str):
    status = sa.case(
        (ManagedSessionTurn.state == "done", _text("succeeded")),
        (ManagedSessionTurn.state == "failed", _text("failed")),
        else_=_text("running"),
    )
    finished = sa.case((ManagedSessionTurn.state.in_(("done", "failed")), ManagedSessionTurn.updated_at))
    return (
        sa.select(
            ManagedSessionTurn.id.label("id"),
            _text("managed_turn").label("kind"),
            ManagedSessionTurn.created_at.label("created_at"),
            Agent.app_id.label("app_id"),
            Agent.name.label("app_name"),
            _text("agent").label("app_mode"),
            _text("managed").label("source"),
            status.label("status"),
            sa.cast(sa.null(), sa.Float).label("elapsed"),
            sa.type_coerce(finished, sa.DateTime).label("finished_at"),
            sa.cast(sa.null(), sa.BigInteger).label("tokens"),
            _text("managed").label("actor_kind"),
            ManagedSessionTurn.session_id.label("actor_id"),
            sa.func.substr(ManagedSessionTurn.error, 1, ERROR_PREVIEW).label("error"),
        )
        .select_from(ManagedSessionTurn)
        .join(ManagedSession, ManagedSession.id == ManagedSessionTurn.session_id)
        .outerjoin(Agent, Agent.id == ManagedSession.agent_id)
        .where(ManagedSessionTurn.tenant_id == tenant_id)
    )


def _statement(tenant_id: str, filters: Filters, *, now: datetime | None = None):
    union = sa.union_all(_messages(tenant_id), _workflow_runs(tenant_id), _managed_turns(tenant_id)).subquery(
        "invocations"
    )
    since = filters.since
    if since is None and filters.until is None:
        since = (now or naive_utc_now()) - timedelta(days=DEFAULT_DAYS)
    stmt = sa.select(union)
    if since is not None:
        stmt = stmt.where(union.c.created_at >= since)
    if filters.until is not None:
        stmt = stmt.where(union.c.created_at < filters.until)
    if filters.app_id:
        stmt = stmt.where(union.c.app_id == filters.app_id)
    if filters.source:
        stmt = stmt.where(union.c.source == filters.source)
    if filters.status:
        stmt = stmt.where(union.c.status == filters.status)
    if filters.keyword:
        pattern = f"%{filters.keyword}%"
        accounts = sa.select(Account.id).where(sa.or_(Account.name.ilike(pattern), Account.email.ilike(pattern)))
        portal = sa.select(EndUserIdentity.end_user_id).where(
            EndUserIdentity.tenant_id == tenant_id,
            sa.or_(EndUserIdentity.display_name.ilike(pattern), EndUserIdentity.external_user_id == filters.keyword),
        )
        stmt = stmt.where(
            sa.or_(
                union.c.app_name.ilike(pattern),
                union.c.actor_id.in_(accounts.scalar_subquery()),
                union.c.actor_id.in_(portal.scalar_subquery()),
            )
        )
    return stmt.order_by(union.c.created_at.desc(), union.c.id.desc())


# -- reading ---------------------------------------------------------------------------------


@dataclass
class Operator:
    kind: str
    id: str | None
    name: str
    detail: str


def _operators(session: Session, rows: list[sa.Row]) -> dict[tuple[str, str], Operator]:
    """Names for the people and sessions behind a page of rows, one lookup per kind."""
    wanted: dict[str, set[str]] = {"account": set(), "end_user": set(), "managed": set()}
    for row in rows:
        if row.actor_id and row.actor_kind in wanted:
            wanted[row.actor_kind].add(str(row.actor_id))
    found: dict[tuple[str, str], Operator] = {}
    if wanted["account"]:
        for account_id, name, email in session.execute(
            sa.select(Account.id, Account.name, Account.email).where(Account.id.in_(wanted["account"]))
        ):
            found["account", str(account_id)] = Operator("account", str(account_id), name or email, email)
    if wanted["end_user"]:
        portal = {
            str(row.end_user_id): row
            for row in session.scalars(
                sa.select(EndUserIdentity).where(EndUserIdentity.end_user_id.in_(wanted["end_user"]))
            )
        }
        for end_user_id, user_type, session_id in session.execute(
            sa.select(EndUser.id, EndUser.type, EndUser.session_id).where(EndUser.id.in_(wanted["end_user"]))
        ):
            key = str(end_user_id)
            if key in portal:
                found["end_user", key] = Operator(
                    "portal_user", portal[key].external_user_id, portal[key].display_name, portal[key].external_user_id
                )
            else:
                found["end_user", key] = Operator("end_user", key, "", f"{user_type}:{session_id}")
    if wanted["managed"]:
        for session_id, title in session.execute(
            sa.select(ManagedSession.id, ManagedSession.title).where(ManagedSession.id.in_(wanted["managed"]))
        ):
            found["managed", str(session_id)] = Operator("managed_session", str(session_id), title or "", "")
    return found


def _elapsed(row: sa.Row) -> float | None:
    if row.elapsed is not None:
        return round(float(row.elapsed), 3)
    if row.finished_at is not None and row.created_at is not None:
        return round((row.finished_at - row.created_at).total_seconds(), 3)
    return None


def _iso(value: datetime) -> str:
    return value.replace(tzinfo=UTC).isoformat()


def to_dict(row: sa.Row, operator: Operator | None) -> dict[str, object]:
    return {
        "id": str(row.id),
        "kind": row.kind,
        "created_at": _iso(row.created_at),
        "app": {"id": str(row.app_id) if row.app_id else None, "name": row.app_name or "", "mode": row.app_mode or ""},
        "source": row.source,
        "status": row.status,
        "elapsed": _elapsed(row),
        "tokens": int(row.tokens) if row.tokens is not None else None,
        "operator": {
            "kind": operator.kind if operator else (row.actor_kind or ""),
            "id": operator.id if operator else (str(row.actor_id) if row.actor_id else None),
            "name": operator.name if operator else "",
            "detail": operator.detail if operator else "",
        },
        "error": row.error or "",
    }


def page(
    session: Session, tenant_id: str, filters: Filters, *, page: int, limit: int
) -> tuple[list[dict[str, object]], int]:
    stmt = _statement(tenant_id, filters)
    total = session.scalar(sa.select(sa.func.count()).select_from(stmt.order_by(None).subquery())) or 0
    rows = list(session.execute(stmt.offset((page - 1) * limit).limit(limit)))
    operators = _operators(session, rows)
    return [to_dict(row, operators.get((row.actor_kind, str(row.actor_id)))) for row in rows], int(total)


def _csv_line(values: list[object]) -> str:
    buffer = io.StringIO()
    csv.writer(buffer).writerow(values)
    return buffer.getvalue()


def export_csv(tenant_id: str, filters: Filters) -> Iterator[str]:
    """The matching runs as CSV, newest first, at most ``MAX_EXPORT_ROWS``.

    A generator with a session of its own, so the response can stream it after the request's own
    session is gone; names are looked up a thousand rows at a time. Starts with a byte order mark
    so Excel reads the Chinese in names as UTF-8.
    """
    yield "\ufeff" + _csv_line(list(CSV_COLUMNS))
    stmt = _statement(tenant_id, filters).limit(MAX_EXPORT_ROWS)
    with get_session_maker()() as session:
        result = session.execute(stmt.execution_options(yield_per=1000))
        for batch in result.partitions(1000):
            rows = list(batch)
            operators = _operators(session, rows)
            for row in rows:
                operator = operators.get((row.actor_kind, str(row.actor_id)))
                elapsed = _elapsed(row)
                yield _csv_line(
                    [
                        _iso(row.created_at),
                        row.app_name or "",
                        row.app_mode or "",
                        row.source,
                        row.status,
                        "" if elapsed is None else elapsed,
                        "" if row.tokens is None else int(row.tokens),
                        operator.kind if operator else (row.actor_kind or ""),
                        operator.name if operator else "",
                        operator.detail if operator else "",
                        row.kind,
                        str(row.id),
                        str(row.app_id) if row.app_id else "",
                        row.error or "",
                    ]
                )
