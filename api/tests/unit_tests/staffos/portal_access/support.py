"""Shared builders for the portal-access tests: identities, rows, and an in-memory Redis."""

from __future__ import annotations

from datetime import datetime
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.orm import Session

from models.account import TenantAccountJoin, TenantAccountRole
from models.agent import Agent, AgentScope, AgentSource, AgentStatus
from models.dataset import Dataset
from models.model import App
from models.skill import Skill
from staffos.portal_access.gateway import DirectoryOrg, DirectoryUser
from staffos.portal_access.identity import VerifiedIdentity
from staffos.portal_access.models import GrantLevel, ResourceGrant, ResourceType, SubjectType

TENANT = str(uuid4())
BASE_TIME = datetime(2026, 10, 19, 10, 0, 0)

ALL_AGENT_CODES = frozenset(
    {
        "agentstudio:agent:read",
        "agentstudio:agent:edit",
        "agentstudio:agent:debug",
        "agentstudio:agent:publish",
        "agentstudio:agent:api-manage",
        "agentstudio:agent:logs",
        "agentstudio:agent:monitor",
        "agentstudio:agent:grant",
        "agentstudio:agent:export",
        "agentstudio:agent:delete",
        "agentstudio:agent:create",
    }
)


def make_identity(
    user_id: str = "1001",
    *,
    org_styles: tuple[str, ...] = ("1.10.100.",),
    codes: frozenset[str] = ALL_AGENT_CODES,
    user_name: str = "zhangsan",
) -> VerifiedIdentity:
    return VerifiedIdentity(
        external_user_id=user_id,
        user_name=user_name,
        display_name="张三",
        org_ids=frozenset(style[:-1].split(".")[-1] for style in org_styles),
        org_styles=frozenset(org_styles),
        function_codes=codes,
    )


def insert(session: Session, model: type, /, **values: object) -> None:
    session.execute(sa.insert(model.__table__).values(**values))


def new_id() -> str:
    return str(uuid4())


def make_app(
    session: Session, *, created_by: str, maintainer: str | None = None, name: str = "app", mode: str = "agent"
) -> str:
    app_id = new_id()
    insert(
        session,
        App,
        id=app_id,
        tenant_id=TENANT,
        name=name,
        mode=mode,
        enable_site=True,
        enable_api=True,
        created_by=created_by,
        maintainer=maintainer,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return app_id


def make_agent(
    session: Session,
    *,
    created_by: str,
    app_id: str | None = None,
    name: str | None = None,
    scope: AgentScope = AgentScope.ROSTER,
) -> str:
    agent_id = new_id()
    # Roster names are unique per workspace.
    name = name or f"agent-{agent_id}"
    insert(
        session,
        Agent,
        id=agent_id,
        tenant_id=TENANT,
        name=name,
        description="",
        role="",
        scope=scope,
        source=AgentSource.AGENT_APP,
        status=AgentStatus.ACTIVE,
        app_id=app_id,
        backing_app_id=app_id,
        created_by=created_by,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return agent_id


def make_skill(session: Session, *, created_by: str | None, name: str | None = None) -> str:
    skill_id = new_id()
    name = name or f"skill-{skill_id[:8]}"
    insert(
        session,
        Skill,
        id=skill_id,
        tenant_id=TENANT,
        name=name,
        display_name=name,
        created_by=created_by,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return skill_id


def make_dataset(
    session: Session,
    *,
    created_by: str,
    maintainer: str | None = None,
    name: str | None = None,
    pipeline_id: str | None = None,
    permission: str = "only_me",
) -> str:
    dataset_id = new_id()
    insert(
        session,
        Dataset,
        id=dataset_id,
        tenant_id=TENANT,
        name=name or f"kb-{dataset_id[:8]}",
        provider="vendor",
        permission=permission,
        created_by=created_by,
        maintainer=maintainer,
        pipeline_id=pipeline_id,
        built_in_field_enabled=False,
        enable_api=True,
        is_multimodal=False,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )
    return dataset_id


def grant(
    session: Session,
    resource_id: str,
    *,
    resource_type: ResourceType = ResourceType.AGENT,
    subject_type: str = SubjectType.USER,
    subject_id: str = "1001",
    subject_provider: str = ResourceGrant.STAFFOS_PROVIDER,
    level: GrantLevel = GrantLevel.VIEW,
    include_descendants: bool = False,
    expires_at: datetime | None = None,
    created_by: str | None = None,
) -> None:
    insert(
        session,
        ResourceGrant,
        id=new_id(),
        subject_provider=subject_provider,
        tenant_id=TENANT,
        resource_type=resource_type.value,
        resource_id=resource_id,
        subject_type=subject_type,
        subject_id=subject_id,
        subject_name="",
        include_descendants=include_descendants,
        level=level.value,
        expires_at=expires_at,
        created_by=created_by or new_id(),
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


def join(session: Session, account_id: str, role: TenantAccountRole) -> None:
    insert(
        session,
        TenantAccountJoin,
        id=new_id(),
        tenant_id=TENANT,
        account_id=account_id,
        role=role,
        current=True,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


class FakeRedis:
    def __init__(self) -> None:
        self.values: dict[str, object] = {}
        self.ttls: dict[str, int] = {}

    def get(self, key: str) -> object:
        return self.values.get(key)

    def setex(self, key: str, ttl: int, value: object) -> None:
        self.values[key] = value
        self.ttls[key] = ttl

    def delete(self, key: str) -> None:
        self.values.pop(key, None)


@pytest.fixture
def fake_redis(monkeypatch: pytest.MonkeyPatch) -> FakeRedis:
    redis = FakeRedis()
    monkeypatch.setattr("staffos.portal_access.identity.redis_client", redis)
    return redis


class FakeDirectory:
    """Two organizations under 1.10, one person inside the grantor's scope and one outside it."""

    def __init__(self) -> None:
        self.orgs = [DirectoryOrg("100", "平台部", "1.10.100.", "10"), DirectoryOrg("101", "测试部", "1.10.101.", "10")]
        self.people = {
            "2002": DirectoryUser("2002", "李四", "lisi", frozenset({"1.10.100."})),
            "3003": DirectoryUser("3003", "王五", "wangwu", frozenset({"9.90."})),
        }

    def my_orgs(self, *_: str) -> list[DirectoryOrg]:
        return self.orgs

    def users(self, *_: str, ids: list[str] | None = None, **__: object) -> list[DirectoryUser]:
        return [self.people[i] for i in ids or [] if i in self.people]

    def user_page(
        self, *_: str, keyword: str | None = None, start: int = 0, limit: int = 20, **__: object
    ) -> tuple[list[DirectoryUser], int]:
        """Everyone, as a system service that forgot to narrow would answer; the caller re-checks."""
        matching = [u for u in self.people.values() if not keyword or keyword in (u.name, u.user_name)]
        return matching[start : start + limit], len(matching)
