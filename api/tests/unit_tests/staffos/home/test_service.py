"""Query-level tests for the overview aggregations.

These run against the full-schema SQLite database the unit-test conftest builds, so they exercise
the real statements rather than mocks. Rows go in through Core inserts rather than the ORM: half
these models are dataclass-mapped and would demand every unrelated column as a constructor
argument, which buries what each test is actually about.

Tenant isolation is asserted per kind and not once globally on purpose -- it is the property that
would leak another workspace's work onto someone's home page, and it is enforced by a different
WHERE clause in each of the seven queries.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.workflow.nodes.human_input.enums import HumanInputFormKind, HumanInputFormStatus
from models.account import Account, TenantAccountRole
from models.agent import Agent, AgentScope, AgentSource, AgentStatus
from models.comment import WorkflowComment, WorkflowCommentMention
from models.dataset import Dataset, Document
from models.enums import FeedbackRating
from models.human_input import HumanInputForm, HumanInputFormRecipient, RecipientType
from models.model import App, MessageAnnotation, MessageFeedback
from models.workflow import Workflow
from staffos.home.service import (
    ActivityKind,
    HomeService,
    SubjectKind,
    TodoKind,
    _console_recipient_account_id,
    _excerpt,
)

TENANT = str(uuid4())
OTHER_TENANT = str(uuid4())
ME = str(uuid4())
COLLEAGUE = str(uuid4())

BASE_TIME = datetime(2026, 8, 27, 10, 0, 0)


def _uuid() -> str:
    return str(uuid4())


def _insert(session: Session, model: type, /, **values: object) -> None:
    session.execute(sa.insert(model.__table__).values(**values))


def _account(session: Session, account_id: str, name: str) -> None:
    _insert(
        session,
        Account,
        id=account_id,
        name=name,
        email=f"{name}@example.test",
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


def _app(
    session: Session,
    app_id: str,
    name: str,
    *,
    tenant_id: str = TENANT,
    created_by: str = COLLEAGUE,
    created_at: datetime = BASE_TIME,
    mode: str = "workflow",
) -> None:
    _insert(
        session,
        App,
        id=app_id,
        tenant_id=tenant_id,
        name=name,
        mode=mode,
        enable_site=True,
        enable_api=True,
        created_by=created_by,
        created_at=created_at,
        updated_at=created_at,
    )


def _agent(
    session: Session,
    name: str,
    *,
    tenant_id: str = TENANT,
    created_by: str = COLLEAGUE,
    created_at: datetime = BASE_TIME,
    scope: AgentScope = AgentScope.ROSTER,
    source: AgentSource = AgentSource.AGENT_APP,
    status: AgentStatus = AgentStatus.ACTIVE,
    with_app: bool = True,
    app_mode: str = "agent",
) -> str:
    """One roster Agent plus the Agent App it is bound to, the way creation writes both."""
    agent_id = _uuid()
    app_id = _uuid() if with_app else None
    if app_id:
        _app(
            session,
            app_id,
            name,
            tenant_id=tenant_id,
            created_by=created_by,
            created_at=created_at,
            mode=app_mode,
        )
    _insert(
        session,
        Agent,
        id=agent_id,
        tenant_id=tenant_id,
        name=name,
        description="",
        role="",
        scope=scope,
        source=source,
        status=status,
        app_id=app_id,
        backing_app_id=app_id,
        created_by=created_by,
        created_at=created_at,
        updated_at=created_at,
    )
    return agent_id


def _dataset(
    session: Session,
    dataset_id: str,
    name: str,
    *,
    tenant_id: str = TENANT,
    updated_at: datetime = BASE_TIME,
) -> None:
    _insert(
        session,
        Dataset,
        id=dataset_id,
        tenant_id=tenant_id,
        name=name,
        created_by=COLLEAGUE,
        updated_by=COLLEAGUE,
        created_at=BASE_TIME,
        updated_at=updated_at,
    )


def _document(
    session: Session,
    dataset_id: str,
    name: str,
    *,
    tenant_id: str = TENANT,
    indexing_status: str = "error",
) -> None:
    _insert(
        session,
        Document,
        id=_uuid(),
        tenant_id=tenant_id,
        dataset_id=dataset_id,
        position=1,
        data_source_type="upload_file",
        batch="batch-1",
        name=name,
        created_from="web",
        created_by=COLLEAGUE,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
        indexing_status=indexing_status,
    )


def _human_input_form(
    session: Session,
    app_id: str,
    *,
    tenant_id: str = TENANT,
    account_id: str | None = ME,
    recipient_type: RecipientType = RecipientType.CONSOLE,
    status: HumanInputFormStatus = HumanInputFormStatus.WAITING,
    expires_in: timedelta = timedelta(days=1),
    created_at: datetime = BASE_TIME,
) -> str:
    form_id = _uuid()
    _insert(
        session,
        HumanInputForm,
        id=form_id,
        tenant_id=tenant_id,
        app_id=app_id,
        node_id="human-input-1",
        form_definition="{}",
        rendered_content="",
        form_kind=HumanInputFormKind.RUNTIME,
        status=status,
        expiration_time=BASE_TIME + expires_in,
        created_at=created_at,
        updated_at=created_at,
    )
    payload = {"TYPE": str(recipient_type), "account_id": account_id}
    _insert(
        session,
        HumanInputFormRecipient,
        id=_uuid(),
        form_id=form_id,
        delivery_id=_uuid(),
        recipient_type=recipient_type,
        recipient_payload=json.dumps(payload),
        access_token=_uuid().replace("-", "")[:22],
        created_at=created_at,
        updated_at=created_at,
    )
    return form_id


def _comment(
    session: Session,
    app_id: str,
    *,
    tenant_id: str = TENANT,
    content: str = "这里的判断逻辑要不要收紧？",
    mentioned: str | None = ME,
    resolved: bool = False,
    created_at: datetime = BASE_TIME,
) -> str:
    comment_id = _uuid()
    _insert(
        session,
        WorkflowComment,
        id=comment_id,
        tenant_id=tenant_id,
        app_id=app_id,
        content=content,
        position_x=0,
        position_y=0,
        created_by=COLLEAGUE,
        resolved=resolved,
        created_at=created_at,
        updated_at=created_at,
    )
    if mentioned:
        _insert(
            session,
            WorkflowCommentMention,
            id=_uuid(),
            comment_id=comment_id,
            mentioned_user_id=mentioned,
        )
    return comment_id


def _dislike(session: Session, app_id: str, *, annotated: bool = False) -> None:
    message_id = _uuid()
    _insert(
        session,
        MessageFeedback,
        id=_uuid(),
        app_id=app_id,
        conversation_id=_uuid(),
        message_id=message_id,
        rating=FeedbackRating.DISLIKE,
        from_source="user",
        from_account_id=COLLEAGUE,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    if annotated:
        _insert(
            session,
            MessageAnnotation,
            id=_uuid(),
            app_id=app_id,
            message_id=message_id,
            question="这条告警是不是误报？",
            content="正确答案",
            account_id=COLLEAGUE,
            created_at=BASE_TIME,
            updated_at=BASE_TIME,
        )


def _published_workflow(
    session: Session,
    app_id: str,
    version: str,
    *,
    tenant_id: str = TENANT,
    created_at: datetime = BASE_TIME,
) -> None:
    _insert(
        session,
        Workflow,
        id=_uuid(),
        tenant_id=tenant_id,
        app_id=app_id,
        type="workflow",
        version=version,
        graph="{}",
        features="{}",
        created_by=COLLEAGUE,
        created_at=created_at,
        updated_at=created_at,
        environment_variables="{}",
        conversation_variables="{}",
        rag_pipeline_variables="{}",
    )


@pytest.fixture(autouse=True)
def frozen_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Pin the wall clock to ``BASE_TIME``.

    ``_human_input_todos`` keeps only the forms whose ``expiration_time`` is still ahead of
    ``naive_utc_now()``. Every fixture here is dated relative to ``BASE_TIME``, so against the
    real clock they all expire once that date passes -- the human-input tests were green on the
    day they were written and red every day after, and the ones asserting an *empty* result went
    on passing because the rows were expired rather than because the filter under test worked.
    Freezing the clock is what makes ``BASE_TIME`` mean "now" instead of "a date in 2026".
    """

    def _now(tz: timezone | None) -> datetime:
        return BASE_TIME.replace(tzinfo=tz)

    # Patch the indirection rather than ``naive_utc_now`` itself: the service imported the
    # function by name, so rebinding the name in ``libs.datetime_utils`` would not reach it.
    monkeypatch.setattr("libs.datetime_utils._now_func", _now)


@pytest.fixture
def session(sqlite_session: Session) -> Session:
    _account(sqlite_session, ME, "张伟")
    _account(sqlite_session, COLLEAGUE, "李敏")
    return sqlite_session


def _kinds(items) -> list[str]:
    return [item.kind for item in items]


def _of_kind(items, kind):
    return [item for item in items if item.kind == kind]


class TestHumanInputTodos:
    def test_groups_waiting_forms_addressed_to_me_by_app(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "值班报告生成")
        _human_input_form(session, app_id)
        _human_input_form(session, app_id)

        items = _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.HUMAN_INPUT_PENDING)

        assert len(items) == 1
        assert items[0].subject_kind == SubjectKind.APP
        assert items[0].subject_name == "值班报告生成"
        assert items[0].count == 2

    def test_ignores_forms_addressed_to_someone_else(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "值班报告生成")
        _human_input_form(session, app_id, account_id=COLLEAGUE)

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.HUMAN_INPUT_PENDING) == []

    def test_ignores_forms_addressed_to_nobody_in_particular(self, session: Session):
        """A console recipient with no account_id means "whoever is at the console". Counting it
        would put the same todo on every member's overview."""
        app_id = _uuid()
        _app(session, app_id, "值班报告生成")
        _human_input_form(session, app_id, account_id=None)

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.HUMAN_INPUT_PENDING) == []

    def test_ignores_submitted_and_expired_forms(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "值班报告生成")
        _human_input_form(session, app_id, status=HumanInputFormStatus.SUBMITTED)
        _human_input_form(session, app_id, expires_in=timedelta(days=-1))

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.HUMAN_INPUT_PENDING) == []

    def test_backstage_recipients_count_too(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "值班报告生成")
        _human_input_form(session, app_id, recipient_type=RecipientType.BACKSTAGE)

        items = _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.HUMAN_INPUT_PENDING)

        assert len(items) == 1

    def test_other_tenants_forms_are_invisible(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "别家的应用", tenant_id=OTHER_TENANT)
        _human_input_form(session, app_id, tenant_id=OTHER_TENANT)

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.HUMAN_INPUT_PENDING) == []


class TestCommentMentionTodos:
    def test_returns_unresolved_mentions_of_me_with_author_and_excerpt(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "日志解析工作流")
        _comment(session, app_id)

        items = _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.COMMENT_MENTION)

        assert len(items) == 1
        assert items[0].subject_name == "日志解析工作流"
        assert items[0].actor_name == "李敏"
        assert items[0].detail == "这里的判断逻辑要不要收紧？"

    def test_skips_resolved_comments(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "日志解析工作流")
        _comment(session, app_id, resolved=True)

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.COMMENT_MENTION) == []

    def test_skips_comments_mentioning_someone_else(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "日志解析工作流")
        _comment(session, app_id, mentioned=COLLEAGUE)

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.COMMENT_MENTION) == []

    def test_other_tenants_comments_are_invisible(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "别家的应用", tenant_id=OTHER_TENANT)
        _comment(session, app_id, tenant_id=OTHER_TENANT)

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.COMMENT_MENTION) == []


class TestAnnotationTodos:
    def test_counts_only_unannotated_dislikes(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "告警研判助手")
        _dislike(session, app_id)
        _dislike(session, app_id)
        _dislike(session, app_id, annotated=True)

        items = _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.ANNOTATION_PENDING)

        assert len(items) == 1
        assert items[0].subject_name == "告警研判助手"
        assert items[0].count == 2

    def test_other_tenants_feedback_is_invisible(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "别家的应用", tenant_id=OTHER_TENANT)
        _dislike(session, app_id)

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.ANNOTATION_PENDING) == []


class TestDocumentErrorTodos:
    def test_groups_failed_documents_by_knowledge_base(self, session: Session):
        dataset_id = _uuid()
        _dataset(session, dataset_id, "攻防案例库")
        _document(session, dataset_id, "案例 A")
        _document(session, dataset_id, "案例 B")
        _document(session, dataset_id, "案例 C", indexing_status="completed")

        items = _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.DOCUMENT_ERROR)

        assert len(items) == 1
        assert items[0].subject_kind == SubjectKind.DATASET
        assert items[0].subject_name == "攻防案例库"
        assert items[0].count == 2

    def test_other_tenants_documents_are_invisible(self, session: Session):
        dataset_id = _uuid()
        _dataset(session, dataset_id, "别家的知识库", tenant_id=OTHER_TENANT)
        _document(session, dataset_id, "案例 A", tenant_id=OTHER_TENANT)

        assert _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.DOCUMENT_ERROR) == []


class TestTodoOrdering:
    def test_dated_items_come_first_newest_first_and_undated_last(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "告警研判助手")
        _comment(session, app_id, created_at=BASE_TIME - timedelta(hours=3))
        _human_input_form(session, app_id, created_at=BASE_TIME)
        dataset_id = _uuid()
        _dataset(session, dataset_id, "攻防案例库")
        _document(session, dataset_id, "案例 A")

        kinds = _kinds(HomeService.todos(session, TENANT, ME, 10))

        assert kinds == [
            TodoKind.HUMAN_INPUT_PENDING,
            TodoKind.COMMENT_MENTION,
            TodoKind.DOCUMENT_ERROR,
        ]

    def test_limit_is_applied_after_merging(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "告警研判助手")
        _comment(session, app_id, created_at=BASE_TIME)
        _human_input_form(session, app_id, created_at=BASE_TIME - timedelta(hours=1))

        assert len(HomeService.todos(session, TENANT, ME, 1)) == 1


class TestActivity:
    def test_reports_one_entry_per_app_for_the_newest_published_version(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "资产测绘助手")
        _published_workflow(session, app_id, "v3", created_at=BASE_TIME - timedelta(days=2))
        _published_workflow(session, app_id, "v4", created_at=BASE_TIME)
        _published_workflow(session, app_id, "draft", created_at=BASE_TIME + timedelta(hours=1))

        items = _of_kind(HomeService.activity(session, TENANT, 10), ActivityKind.APP_PUBLISHED)

        assert len(items) == 1
        assert items[0].detail == "v4"
        assert items[0].actor_name == "李敏"

    def test_two_snapshots_written_at_the_same_instant_are_one_entry(self, session: Session):
        # A publish that writes more than one workflow row would otherwise match the "newest per
        # app" join twice, and both rows carry the same key.
        app_id = _uuid()
        _app(session, app_id, "值班报告生成")
        _published_workflow(session, app_id, "v7", created_at=BASE_TIME)
        _published_workflow(session, app_id, "v7", created_at=BASE_TIME)

        items = _of_kind(HomeService.activity(session, TENANT, 10), ActivityKind.APP_PUBLISHED)

        assert len(items) == 1

    def test_reports_created_apps_and_updated_datasets(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "钓鱼邮件识别", created_at=BASE_TIME)
        dataset_id = _uuid()
        _dataset(session, dataset_id, "攻防案例库", updated_at=BASE_TIME - timedelta(hours=1))

        items = HomeService.activity(session, TENANT, 10)

        assert _kinds(items) == [ActivityKind.APP_CREATED, ActivityKind.DATASET_UPDATED]
        assert items[0].subject_name == "钓鱼邮件识别"
        assert items[1].actor_name == "李敏"

    def test_an_agent_is_reported_as_an_agent_rather_than_as_its_app(self, session: Session):
        # Creating an Agent writes an App row too. Reporting that row would name the Agent and
        # then open the app editor behind it, which is not where the roster sends anyone.
        agent_id = _agent(session, "模型评测-deepseek")

        items = HomeService.activity(session, TENANT, 10)

        assert _kinds(items) == [ActivityKind.AGENT_CREATED]
        assert items[0].subject_kind == SubjectKind.AGENT
        assert items[0].subject_id == agent_id
        assert items[0].subject_name == "模型评测-deepseek"
        assert items[0].actor_name == "李敏"

    def test_workflow_only_agents_and_their_hidden_apps_are_not_news(self, session: Session):
        # An inline Agent lives inside one draft workflow: it has no console page, and the app
        # backing its runtime is deliberately hidden from every workspace list.
        _agent(session, "内联智能体", scope=AgentScope.WORKFLOW_ONLY, source=AgentSource.WORKFLOW)

        assert HomeService.activity(session, TENANT, 10) == []

    def test_archived_agents_and_deleted_apps_drop_out(self, session: Session):
        _agent(session, "已归档", status=AgentStatus.ARCHIVED)
        _agent(session, "没有应用的", with_app=False)

        assert HomeService.activity(session, TENANT, 10) == []

    def test_other_tenants_agents_are_invisible(self, session: Session):
        _agent(session, "别家的智能体", tenant_id=OTHER_TENANT)

        assert HomeService.activity(session, TENANT, 10) == []

    def test_other_tenants_activity_is_invisible(self, session: Session):
        app_id = _uuid()
        _app(session, app_id, "别家的应用", tenant_id=OTHER_TENANT)
        _published_workflow(session, app_id, "v1", tenant_id=OTHER_TENANT)
        _dataset(session, _uuid(), "别家的知识库", tenant_id=OTHER_TENANT)

        assert HomeService.activity(session, TENANT, 10) == []

    def test_limit_is_applied_after_merging(self, session: Session):
        _app(session, _uuid(), "钓鱼邮件识别", created_at=BASE_TIME)
        _app(session, _uuid(), "合规检查助手", created_at=BASE_TIME - timedelta(hours=1))

        assert len(HomeService.activity(session, TENANT, 1)) == 1


class TestRecipientPayloadParsing:
    def test_reads_account_id_from_a_console_payload(self):
        payload = json.dumps({"TYPE": "console", "account_id": ME})

        assert _console_recipient_account_id(RecipientType.CONSOLE, payload) == ME

    def test_email_recipients_never_match(self):
        payload = json.dumps({"TYPE": "email_member", "user_id": ME, "email": "a@b.test"})

        assert _console_recipient_account_id(RecipientType.EMAIL_MEMBER, payload) is None

    @pytest.mark.parametrize(
        "payload",
        ["not json", "[]", '{"TYPE": "console"}', '{"TYPE": "console", "account_id": ""}'],
    )
    def test_unusable_payloads_address_nobody(self, payload: str):
        assert _console_recipient_account_id(RecipientType.CONSOLE, payload) is None


class TestExcerpt:
    def test_collapses_whitespace(self):
        assert _excerpt("  两行\n合成一行  ") == "两行 合成一行"

    def test_truncates_long_text(self):
        assert _excerpt("啊" * 100) == "啊" * 60 + "…"

    def test_empty_is_none(self):
        assert _excerpt("") is None
        assert _excerpt(None) is None


class TestOwnershipScoping:
    """The overview under enterprise data scoping: apps and agents narrow to the reader.

    Knowledge bases stay workspace-wide on purpose -- they are shared assets, and the product
    decision was to scope what people build, not what they build it from.
    """

    @pytest.fixture(autouse=True)
    def scoping_on(self, config_overrides: Callable[..., None]) -> None:
        config_overrides(STAFFOS_DATA_SCOPING_ENABLED=True)

    @pytest.fixture
    def as_account(self, monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
        def sign_in(account_id: str, role: TenantAccountRole) -> None:
            monkeypatch.setattr(
                "libs.login.current_account_with_tenant_optional",
                lambda: (SimpleNamespace(id=account_id, role=role), TENANT),
            )

        return sign_in

    def test_only_my_own_apps_and_agents_are_news(self, session: Session, as_account: Callable[..., None]):
        _app(session, _uuid(), "我的应用", created_by=ME)
        _app(session, _uuid(), "同事的应用", created_by=COLLEAGUE)
        _agent(session, "我的智能体", created_by=ME)
        _agent(session, "同事的智能体", created_by=COLLEAGUE)
        as_account(ME, TenantAccountRole.EDITOR)

        names = {item.subject_name for item in HomeService.activity(session, TENANT, 10)}

        assert names == {"我的应用", "我的智能体"}

    def test_admins_still_see_the_whole_workspace(self, session: Session, as_account: Callable[..., None]):
        _app(session, _uuid(), "同事的应用", created_by=COLLEAGUE)
        as_account(ME, TenantAccountRole.ADMIN)

        assert _kinds(HomeService.activity(session, TENANT, 10)) == [ActivityKind.APP_CREATED]

    def test_a_busy_colleague_cannot_crowd_me_out_of_my_own_publishes(
        self, session: Session, as_account: Callable[..., None]
    ):
        # The publish query picks the newest publish per app in a subquery capped at
        # _PER_KIND_LIMIT. Scoping only the outer statement would let this colleague fill that
        # cap and leave me with an empty page -- see `_owned_app_filters_for`.
        for index in range(25):
            busy_app_id = _uuid()
            _app(session, busy_app_id, f"同事的应用{index}", created_by=COLLEAGUE)
            _published_workflow(session, busy_app_id, "v1", created_at=BASE_TIME - timedelta(minutes=index))
        my_app_id = _uuid()
        _app(session, my_app_id, "我的应用", created_by=ME)
        _published_workflow(session, my_app_id, "v1", created_at=BASE_TIME - timedelta(days=1))
        as_account(ME, TenantAccountRole.EDITOR)

        published = _of_kind(HomeService.activity(session, TENANT, 30), ActivityKind.APP_PUBLISHED)

        assert [item.subject_name for item in published] == ["我的应用"]

    def test_a_todo_never_points_at_an_app_i_cannot_open(self, session: Session, as_account: Callable[..., None]):
        mine = _uuid()
        theirs = _uuid()
        _app(session, mine, "我的应用", created_by=ME)
        _app(session, theirs, "同事的应用", created_by=COLLEAGUE)
        _dislike(session, mine)
        _dislike(session, theirs)
        as_account(ME, TenantAccountRole.EDITOR)

        pending = _of_kind(HomeService.todos(session, TENANT, ME, 10), TodoKind.ANNOTATION_PENDING)

        assert [item.subject_name for item in pending] == ["我的应用"]

    def test_knowledge_bases_stay_shared(self, session: Session, as_account: Callable[..., None]):
        _dataset(session, _uuid(), "同事的知识库", updated_at=BASE_TIME)
        as_account(ME, TenantAccountRole.EDITOR)

        assert _kinds(HomeService.activity(session, TENANT, 10)) == [ActivityKind.DATASET_UPDATED]
