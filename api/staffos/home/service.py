"""Cross-app aggregation for the overview page.

Every item the page renders -- a todo or an activity entry -- comes back in the same envelope
(``HomeItem``), discriminated by ``kind``. One shape rather than four keeps the controller free of
per-kind branching and lets the frontend hold the copy: the backend says *what happened to which
subject*, the locale files say how to phrase it. Nothing here returns a URL, because which console
route a subject opens at is a frontend concern and would otherwise have to be kept in sync across
two repositories' worth of routing.

Timestamps go out as epoch seconds through ``to_timestamp``, the same helper every upstream
endpoint uses, so the frontend's relative-time formatting behaves identically here.

## What is deliberately not here

**Failed publishes.** The overview design carried a "publishing failed" todo. Publishing an app is
a synchronous request: it either returns an error to the browser or it succeeds, and nothing is
written for a failure. There is no table to query, so the kind does not exist. Adding it would
mean recording publish attempts, which is a change to upstream's publish path.

**A real activity feed.** ``ACTIVITY`` kinds are derived from the ``created_at`` / ``updated_at``
columns of things that already exist -- published workflow versions, apps, agents, datasets -- not
from an event log. That means it can only ever show the *latest* state of each row: two publishes
of the same app an hour apart appear as one entry, and a deletion erases its own history. A faithful feed
needs an events table written on each action; this approximation exists so the section can ship
without one.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.workflow.nodes.human_input.enums import HumanInputFormStatus
from libs.datetime_utils import naive_utc_now
from libs.helper import to_timestamp
from models.account import Account
from models.agent import APP_BACKED_AGENT_SOURCES, Agent, AgentScope, AgentStatus
from models.comment import WorkflowComment, WorkflowCommentMention
from models.dataset import Dataset, Document
from models.enums import AppStatus, FeedbackRating
from models.human_input import HumanInputForm, HumanInputFormRecipient, RecipientType
from models.model import App, AppMode, MessageAnnotation, MessageFeedback
from models.workflow import Workflow
from staffos.scoping import visibility

logger = logging.getLogger(__name__)

# How many rows each individual query may return before merging. Generous enough that the merged
# list is never starved by one noisy kind, small enough that a workspace with thousands of stale
# dislikes cannot turn the overview into a slow page.
_PER_KIND_LIMIT = 20

# Human-input forms are filtered in Python (see `_human_input_todos`), so the query has to over-
# fetch to survive that filter. Bounded separately for the same reason it exists.
_HUMAN_INPUT_SCAN_LIMIT = 200

# Longest comment excerpt carried into the todo list. The row is one line in a 748px card.
_COMMENT_EXCERPT_CHARS = 60


class TodoKind(StrEnum):
    """What kind of work is waiting on the current account."""

    HUMAN_INPUT_PENDING = "human_input_pending"
    COMMENT_MENTION = "comment_mention"
    ANNOTATION_PENDING = "annotation_pending"
    DOCUMENT_ERROR = "document_error"


class ActivityKind(StrEnum):
    """What the team did recently."""

    APP_PUBLISHED = "app_published"
    APP_CREATED = "app_created"
    AGENT_CREATED = "agent_created"
    DATASET_UPDATED = "dataset_updated"


class SubjectKind(StrEnum):
    """What the item is *about*, which is what tells the frontend where to navigate."""

    APP = "app"
    DATASET = "dataset"
    # An Agent Roster entry, not the Agent App row that backs it. The App id would open the app
    # editor, which is a surface the roster deliberately never links to.
    AGENT = "agent"


@dataclass(frozen=True)
class HomeItem:
    """One row in either list.

    ``count`` is 1 for items that name a single event (a mention) and the group size for items
    that aggregate (eight unannotated dislikes on one app). ``detail`` carries the one extra
    fragment a kind needs -- a comment excerpt, a workflow version -- and is None where the kind
    has none.
    """

    kind: str
    key: str
    subject_kind: SubjectKind
    subject_id: str
    subject_name: str
    count: int = 1
    actor_name: str | None = None
    detail: str | None = None
    happened_at: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": str(self.kind),
            "key": self.key,
            "subject_kind": str(self.subject_kind),
            "subject_id": self.subject_id,
            "subject_name": self.subject_name,
            "count": self.count,
            "actor_name": self.actor_name,
            "detail": self.detail,
            "happened_at": self.happened_at,
        }


def _owned_app_filters() -> list[sa.ColumnElement[bool]]:
    """Ownership scoping for a statement that already has ``App`` in its FROM clause.

    Empty when nothing is scoped -- an admin, or any path without an authenticated account --
    so it splices into a ``where()`` unconditionally.
    """
    account_id = visibility.scoped_account_id()
    if account_id is None:
        return []
    return [visibility.app_owned_by(account_id)]


def _owned_app_filters_for(app_id_column: Any) -> list[sa.ColumnElement[bool]]:
    """Same rule, expressed for a statement that only carries an app id.

    The subquery that picks the newest publish per app has no App to join against, and pushing
    the condition outward instead would fill the caller's page limit with other people's rows
    and then drop them -- an empty overview for anyone who is not the busiest publisher in the
    workspace.
    """
    account_id = visibility.scoped_account_id()
    if account_id is None:
        return []
    return [sa.exists().where(App.id == app_id_column, visibility.app_owned_by(account_id))]


def _owned_agent_filters() -> list[sa.ColumnElement[bool]]:
    """Ownership scoping for a statement selecting from ``agents``."""
    account_id = visibility.scoped_account_id()
    if account_id is None:
        return []
    return [visibility.agent_owned_by(account_id)]


def _sort_key(item: HomeItem) -> int:
    """Newest first, with undated items last rather than first.

    Aggregated todos (unannotated dislikes, failed documents) carry no single timestamp. Sorting
    them as 0 would bury them under every dated item; -1 would float them to the top ahead of a
    mention from a minute ago. They sit at the bottom, which matches how the design orders them.
    """
    return item.happened_at if item.happened_at is not None else 0


def _excerpt(text: str | None) -> str | None:
    if not text:
        return None

    flat = " ".join(text.split())
    if len(flat) <= _COMMENT_EXCERPT_CHARS:
        return flat
    return flat[:_COMMENT_EXCERPT_CHARS] + "…"


class HomeService:
    """Read-only aggregations. Nothing here writes.

    Every query is scoped to one tenant, and -- for the app and agent kinds -- to what the
    reader owns, so the overview never names a resource its reader cannot open. See
    ``staffos.scoping.visibility`` for the ownership rule; knowledge bases stay workspace-wide.
    """

    @staticmethod
    def todos(session: Session, tenant_id: str, account_id: str, limit: int) -> list[HomeItem]:
        """Work waiting on this account, newest first.

        The four kinds are independent queries rather than one union: they have no shared join
        and combining them would produce a statement no index helps.
        """
        items: list[HomeItem] = [
            *_human_input_todos(session, tenant_id, account_id),
            *_comment_mention_todos(session, tenant_id, account_id),
            *_annotation_todos(session, tenant_id),
            *_document_error_todos(session, tenant_id),
        ]
        items.sort(key=_sort_key, reverse=True)
        return items[:limit]

    @staticmethod
    def activity(session: Session, tenant_id: str, limit: int) -> list[HomeItem]:
        """What changed in this workspace recently, newest first."""
        items: list[HomeItem] = [
            *_app_published_activity(session, tenant_id),
            *_app_created_activity(session, tenant_id),
            *_agent_created_activity(session, tenant_id),
            *_dataset_updated_activity(session, tenant_id),
        ]
        items.sort(key=_sort_key, reverse=True)
        return items[:limit]


def _console_recipient_account_id(recipient_type: RecipientType, payload: str) -> str | None:
    """Pull the addressee out of a recipient row, or None if it names nobody.

    ``recipient_payload`` is a JSON blob rather than columns, so this cannot be a WHERE clause on
    any database we support. A payload that fails to parse is treated as addressing nobody: a
    malformed row should drop one todo, not fail the page.
    """
    if recipient_type not in (RecipientType.CONSOLE, RecipientType.BACKSTAGE):
        return None

    try:
        parsed = json.loads(payload)
    except (TypeError, ValueError):
        logger.warning("staffos home: unparseable human-input recipient payload")
        return None

    if not isinstance(parsed, dict):
        return None

    account_id = parsed.get("account_id")
    return account_id if isinstance(account_id, str) and account_id else None


def _human_input_todos(session: Session, tenant_id: str, account_id: str) -> list[HomeItem]:
    """Forms a workflow handed to this person and is still waiting on.

    Grouped by app, because the design shows one row per app ("2 个人工确认环节在等你") rather than
    one row per form.

    Only forms addressed to this account by id are counted. A console recipient may carry no
    ``account_id`` at all, which means "whoever is at the console"; counting those would put the
    same todo on every member's overview, so they are skipped. A form nobody is named on is
    reachable from the run it belongs to, which is where it was always reached from.
    """
    now = naive_utc_now()
    stmt = (
        sa.select(
            HumanInputForm.id,
            HumanInputForm.app_id,
            App.name.label("app_name"),
            HumanInputForm.created_at,
            HumanInputFormRecipient.recipient_type,
            HumanInputFormRecipient.recipient_payload,
        )
        .join(HumanInputFormRecipient, HumanInputFormRecipient.form_id == HumanInputForm.id)
        .join(App, App.id == HumanInputForm.app_id)
        .where(
            HumanInputForm.tenant_id == tenant_id,
            HumanInputForm.status == HumanInputFormStatus.WAITING,
            HumanInputForm.expiration_time > now,
            HumanInputFormRecipient.recipient_type.in_([RecipientType.CONSOLE, RecipientType.BACKSTAGE]),
        )
        .order_by(HumanInputForm.created_at.desc())
        .limit(_HUMAN_INPUT_SCAN_LIMIT)
    )

    # app_id -> (app name, the form ids seen, the newest created_at). Dicts keep insertion order,
    # and the statement is already newest-first, so the first form seen for an app is the newest.
    grouped: dict[str, tuple[str, set[str], Any]] = {}
    for form_id, app_id, app_name, created_at, recipient_type, payload in session.execute(stmt):
        if _console_recipient_account_id(recipient_type, payload) != account_id:
            continue

        app_key = str(app_id)
        # A form can have several recipient rows; count each form once.
        name, form_ids, latest = grouped.setdefault(app_key, (app_name, set(), created_at))
        form_ids.add(str(form_id))
        grouped[app_key] = (name, form_ids, latest)

    return [
        HomeItem(
            kind=TodoKind.HUMAN_INPUT_PENDING,
            key=f"{TodoKind.HUMAN_INPUT_PENDING}:{app_id}",
            subject_kind=SubjectKind.APP,
            subject_id=app_id,
            subject_name=name,
            count=len(form_ids),
            happened_at=to_timestamp(latest),
        )
        for app_id, (name, form_ids, latest) in grouped.items()
    ]


def _comment_mention_todos(session: Session, tenant_id: str, account_id: str) -> list[HomeItem]:
    """Unresolved workflow comments that name this account.

    One row per comment rather than per app: the design shows who said it and where, which does
    not survive grouping.
    """
    stmt = (
        sa.select(
            WorkflowComment.id,
            WorkflowComment.app_id,
            App.name.label("app_name"),
            WorkflowComment.content,
            WorkflowComment.created_at,
            Account.name.label("author_name"),
        )
        .join(WorkflowCommentMention, WorkflowCommentMention.comment_id == WorkflowComment.id)
        .join(App, App.id == WorkflowComment.app_id)
        .outerjoin(Account, Account.id == WorkflowComment.created_by)
        .where(
            WorkflowComment.tenant_id == tenant_id,
            WorkflowComment.resolved.is_(False),
            WorkflowCommentMention.mentioned_user_id == account_id,
        )
        .order_by(WorkflowComment.created_at.desc())
        .limit(_PER_KIND_LIMIT)
    )

    return [
        HomeItem(
            kind=TodoKind.COMMENT_MENTION,
            key=f"{TodoKind.COMMENT_MENTION}:{comment_id}",
            subject_kind=SubjectKind.APP,
            subject_id=str(app_id),
            subject_name=app_name,
            actor_name=author_name,
            detail=_excerpt(content),
            happened_at=to_timestamp(created_at),
        )
        for comment_id, app_id, app_name, content, created_at, author_name in session.execute(stmt)
    ]


def _annotation_todos(session: Session, tenant_id: str) -> list[HomeItem]:
    """Answers a user marked with a thumbs-down that nobody has annotated yet.

    Annotating is workspace work, so this is not narrowed to who wrote the answer -- but it is
    narrowed to apps the reader can open, since a todo pointing at a 404 is not a todo.
    """
    annotated = sa.select(MessageAnnotation.id).where(MessageAnnotation.message_id == MessageFeedback.message_id)
    stmt = (
        sa.select(
            MessageFeedback.app_id,
            App.name.label("app_name"),
            sa.func.count().label("pending"),
            sa.func.max(MessageFeedback.created_at).label("latest"),
        )
        .join(App, App.id == MessageFeedback.app_id)
        .where(
            App.tenant_id == tenant_id,
            MessageFeedback.rating == FeedbackRating.DISLIKE,
            ~sa.exists(annotated),
            *_owned_app_filters(),
        )
        .group_by(MessageFeedback.app_id, App.name)
        .order_by(sa.func.count().desc())
        .limit(_PER_KIND_LIMIT)
    )

    return [
        HomeItem(
            kind=TodoKind.ANNOTATION_PENDING,
            key=f"{TodoKind.ANNOTATION_PENDING}:{app_id}",
            subject_kind=SubjectKind.APP,
            subject_id=str(app_id),
            subject_name=app_name,
            count=pending,
            happened_at=to_timestamp(latest),
        )
        for app_id, app_name, pending, latest in session.execute(stmt)
    ]


def _document_error_todos(session: Session, tenant_id: str) -> list[HomeItem]:
    """Knowledge-base documents whose indexing ended in an error, grouped by knowledge base."""
    stmt = (
        sa.select(
            Document.dataset_id,
            Dataset.name.label("dataset_name"),
            sa.func.count().label("failed"),
        )
        .join(Dataset, Dataset.id == Document.dataset_id)
        .where(
            Document.tenant_id == tenant_id,
            Document.indexing_status == "error",
        )
        .group_by(Document.dataset_id, Dataset.name)
        .order_by(sa.func.count().desc())
        .limit(_PER_KIND_LIMIT)
    )

    return [
        HomeItem(
            kind=TodoKind.DOCUMENT_ERROR,
            key=f"{TodoKind.DOCUMENT_ERROR}:{dataset_id}",
            subject_kind=SubjectKind.DATASET,
            subject_id=str(dataset_id),
            subject_name=dataset_name,
            count=failed,
        )
        for dataset_id, dataset_name, failed in session.execute(stmt)
    ]


def _app_published_activity(session: Session, tenant_id: str) -> list[HomeItem]:
    """The most recent published version of each app.

    ``workflows`` holds one row per published snapshot plus one draft per app, so filtering out
    ``VERSION_DRAFT`` leaves exactly the publish history. Only the newest per app is kept -- an
    app published four times today should be one line, not four.
    """
    latest = (
        sa.select(
            Workflow.app_id,
            sa.func.max(Workflow.created_at).label("published_at"),
        )
        .where(
            Workflow.tenant_id == tenant_id,
            Workflow.version != Workflow.VERSION_DRAFT,
            *_owned_app_filters_for(Workflow.app_id),
        )
        .group_by(Workflow.app_id)
        .order_by(sa.func.max(Workflow.created_at).desc())
        .limit(_PER_KIND_LIMIT)
        .subquery()
    )
    stmt = (
        sa.select(
            Workflow.app_id,
            App.name.label("app_name"),
            Workflow.version,
            Workflow.created_at,
            Account.name.label("author_name"),
        )
        .join(
            latest,
            sa.and_(
                latest.c.app_id == Workflow.app_id,
                latest.c.published_at == Workflow.created_at,
            ),
        )
        .join(App, App.id == Workflow.app_id)
        .outerjoin(Account, Account.id == Workflow.created_by)
        # Agent Apps publish a config snapshot rather than a workflow, so this is defensive
        # rather than load-bearing -- but an Agent that ever did write one here would come out
        # as an app row, and link to the app editor. See `_app_created_activity`.
        .where(Workflow.tenant_id == tenant_id, App.mode != AppMode.AGENT, *_owned_app_filters())
    )

    # Two snapshots of one app can share a created_at to the microsecond -- a publish that wrote
    # more than one row. The join then returns both, and since the key is per app they would be
    # one item rendered twice. Keep the first.
    items: dict[str, HomeItem] = {}
    for app_id, app_name, version, created_at, author_name in session.execute(stmt):
        key = str(app_id)
        items.setdefault(
            key,
            HomeItem(
                kind=ActivityKind.APP_PUBLISHED,
                key=f"{ActivityKind.APP_PUBLISHED}:{key}",
                subject_kind=SubjectKind.APP,
                subject_id=key,
                subject_name=app_name,
                actor_name=author_name,
                detail=version,
                happened_at=to_timestamp(created_at),
            ),
        )

    return list(items.values())


def _app_created_activity(session: Session, tenant_id: str) -> list[HomeItem]:
    """Apps someone created, excluding the ones that are really Agents.

    An Agent owns an App row (``AppMode.AGENT``) the same way it owns a snapshot: creating an
    Agent writes both. Reporting that row here would name the Agent and then open the app editor
    behind it, which is why ``_agent_created_activity`` reports those instead. The same filter
    also hides the internal apps that back workflow-only Agents, which are not a resource anyone
    can open at all.
    """
    stmt = (
        sa.select(
            App.id,
            App.name,
            App.created_at,
            Account.name.label("author_name"),
        )
        .outerjoin(Account, Account.id == App.created_by)
        .where(
            App.tenant_id == tenant_id,
            App.is_universal.is_(False),
            App.mode != AppMode.AGENT,
            *_owned_app_filters(),
        )
        .order_by(App.created_at.desc())
        .limit(_PER_KIND_LIMIT)
    )

    return [
        HomeItem(
            kind=ActivityKind.APP_CREATED,
            key=f"{ActivityKind.APP_CREATED}:{app_id}",
            subject_kind=SubjectKind.APP,
            subject_id=str(app_id),
            subject_name=name,
            actor_name=author_name,
            happened_at=to_timestamp(created_at),
        )
        for app_id, name, created_at, author_name in session.execute(stmt)
    ]


def _agent_created_activity(session: Session, tenant_id: str) -> list[HomeItem]:
    """Agents someone added to the roster.

    Only the ones the console can actually open: roster-scoped, still active, and backed by an
    Agent App that has not been deleted. Workflow-only Agents live inside one draft workflow and
    have no page of their own, so they are nobody's news.

    The subject is the ``agents`` row rather than its App, because ``/agents/<id>`` is keyed by
    the Agent id -- see `AgentRosterService.get_agent_app_model`.
    """
    stmt = (
        sa.select(
            Agent.id,
            Agent.name,
            Agent.created_at,
            Account.name.label("author_name"),
        )
        .join(
            App,
            sa.and_(
                App.id == Agent.app_id,
                App.tenant_id == tenant_id,
                App.mode == AppMode.AGENT,
                App.status == AppStatus.NORMAL,
            ),
        )
        .outerjoin(Account, Account.id == Agent.created_by)
        .where(
            Agent.tenant_id == tenant_id,
            Agent.scope == AgentScope.ROSTER,
            Agent.status == AgentStatus.ACTIVE,
            Agent.source.in_(APP_BACKED_AGENT_SOURCES),
            *_owned_agent_filters(),
        )
        .order_by(Agent.created_at.desc())
        .limit(_PER_KIND_LIMIT)
    )

    return [
        HomeItem(
            kind=ActivityKind.AGENT_CREATED,
            key=f"{ActivityKind.AGENT_CREATED}:{agent_id}",
            subject_kind=SubjectKind.AGENT,
            subject_id=str(agent_id),
            subject_name=name,
            actor_name=author_name,
            happened_at=to_timestamp(created_at),
        )
        for agent_id, name, created_at, author_name in session.execute(stmt)
    ]


def _dataset_updated_activity(session: Session, tenant_id: str) -> list[HomeItem]:
    """Knowledge bases touched recently.

    ``updated_by`` is nullable and falls back to the creator, so the line always names somebody.
    """
    stmt = (
        sa.select(
            Dataset.id,
            Dataset.name,
            Dataset.updated_at,
            Account.name.label("author_name"),
        )
        .outerjoin(Account, Account.id == sa.func.coalesce(Dataset.updated_by, Dataset.created_by))
        .where(Dataset.tenant_id == tenant_id)
        .order_by(Dataset.updated_at.desc())
        .limit(_PER_KIND_LIMIT)
    )

    return [
        HomeItem(
            kind=ActivityKind.DATASET_UPDATED,
            key=f"{ActivityKind.DATASET_UPDATED}:{dataset_id}",
            subject_kind=SubjectKind.DATASET,
            subject_id=str(dataset_id),
            subject_name=name,
            actor_name=author_name,
            happened_at=to_timestamp(updated_at),
        )
        for dataset_id, name, updated_at, author_name in session.execute(stmt)
    ]


def items_to_dicts(items: Sequence[HomeItem]) -> list[dict[str, Any]]:
    return [item.to_dict() for item in items]
