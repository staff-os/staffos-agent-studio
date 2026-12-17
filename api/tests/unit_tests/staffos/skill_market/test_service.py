"""Install, check and update, end to end on upstream's own skill service over the unit-test database.

SkillHub is a fake serving real packages with real fingerprints; everything on this side --
creating the skill, replacing its draft, publishing it -- is upstream's code, so a change there
that breaks the market shows here.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.account import TenantAccountRole
from models.model import Tag, TagBinding
from models.skill import Skill, SkillDraftFile
from services.skill_management_service import SkillCreatePayload, SkillManagementService, SkillPublishPayload
from staffos.portal_access.identity import GatewayCredentials
from staffos.skill_market import MARKET_TAG
from staffos.skill_market.models import SkillMarketInstall
from staffos.skill_market.service import Caller, MarketError, SkillMarketService
from tests.unit_tests.staffos.migration.support import FakeStorage, make_account, make_tenant
from tests.unit_tests.staffos.portal_access.support import make_identity
from tests.unit_tests.staffos.skill_market.support import FakeSkillHub, skill_md

V1 = {"SKILL.md": skill_md("Code Review", "Reviews code."), "scripts/run.sh": "echo 1\n"}
V2 = {"SKILL.md": skill_md("Code Review", "Reviews code, faster."), "scripts/run.sh": "echo 2\n"}


@pytest.fixture(autouse=True)
def fake_storage(monkeypatch: pytest.MonkeyPatch) -> FakeStorage:
    fake = FakeStorage()
    monkeypatch.setattr("core.tools.tool_file_manager.storage", fake)
    monkeypatch.setattr("services.skill_management_service.storage", fake)
    return fake


@pytest.fixture
def hub() -> FakeSkillHub:
    hub = FakeSkillHub()
    hub.add("team", "code-review", {"1.0.0": V1})
    return hub


@pytest.fixture
def skills() -> SkillManagementService:
    return SkillManagementService()


@pytest.fixture
def market(hub: FakeSkillHub, skills: SkillManagementService) -> SkillMarketService:
    return SkillMarketService(client=hub, skills=skills)  # type: ignore[arg-type]


@pytest.fixture
def workspace(sqlite_session: Session) -> tuple[str, str]:
    tenant = make_tenant(sqlite_session)
    owner = make_account(sqlite_session, tenant)
    sqlite_session.commit()
    return tenant, owner


def _caller(tenant: str, account: str) -> Caller:
    return Caller(tenant, account, make_identity(), GatewayCredentials("session", "UA"))


def _skill(session: Session, skill_id: str) -> Skill:
    session.expire_all()
    skill = session.get(Skill, skill_id)
    assert skill is not None
    return skill


def _skill_md(session: Session, skill_id: str) -> str:
    text = session.scalar(
        select(SkillDraftFile.content_text).where(
            SkillDraftFile.skill_id == skill_id, SkillDraftFile.path == "SKILL.md"
        )
    )
    assert text is not None
    return text


class TestInstall:
    def test_makes_a_published_tagged_skill_under_a_valid_name(self, sqlite_session, market, skills, workspace):
        tenant, owner = workspace

        result = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)

        skill = _skill(sqlite_session, result["skill_id"])
        assert (skill.name, skill.display_name, skill.created_by) == ("code-review", "代码评审", owner)
        assert skill.latest_published_version_id is not None
        assert "name: code-review" in _skill_md(sqlite_session, skill.id)
        versions = skills.list_versions(tenant_id=tenant, skill_id=skill.id)["data"]
        assert [version["version_name"] for version in versions] == ["1.0.0"]
        tags = sqlite_session.scalars(
            select(Tag.name).join(TagBinding, TagBinding.tag_id == Tag.id).where(TagBinding.target_id == skill.id)
        ).all()
        assert tags == [MARKET_TAG]
        assert market.installs(_caller(tenant, owner)) == [
            {
                "skill_id": skill.id,
                "namespace": "team",
                "slug": "code-review",
                "installed_version": "1.0.0",
                "installed_at": market.installs(_caller(tenant, owner))[0]["installed_at"],
                "locally_modified": False,
            }
        ]

    def test_a_taken_name_gets_the_namespace(self, market, skills, workspace):
        tenant, owner = workspace
        skills.create_skill(
            tenant_id=tenant, user_id=owner, payload=SkillCreatePayload(name="code-review", description="mine")
        )

        result = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)

        assert result["name"] == "code-review-team"

    def test_the_same_skill_twice_is_refused(self, market, workspace):
        tenant, owner = workspace
        first = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)

        with pytest.raises(MarketError) as raised:
            market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)

        assert (raised.value.code, raised.value.status) == ("already_installed", 409)
        assert raised.value.details["skill_id"] == first["skill_id"]

    def test_installs_again_once_the_skill_was_deleted(self, sqlite_session, market, skills, workspace):
        tenant, owner = workspace
        first = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)
        skills.delete_skill(tenant_id=tenant, skill_id=first["skill_id"])

        again = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)

        assert again["name"] == "code-review"
        rows = sqlite_session.scalars(select(SkillMarketInstall.skill_id)).all()
        assert rows == [again["skill_id"]]

    def test_a_package_that_does_not_match_its_fingerprint_is_refused(self, sqlite_session, market, hub, workspace):
        tenant, owner = workspace
        hub.corrupt_downloads = True

        with pytest.raises(MarketError) as raised:
            market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)

        assert (raised.value.code, raised.value.status) == ("fingerprint_mismatch", 502)
        assert sqlite_session.scalars(select(Skill).where(Skill.tenant_id == tenant)).all() == []

    def test_a_failure_after_creating_the_skill_removes_it(
        self, sqlite_session, market, skills, workspace, monkeypatch
    ):
        tenant, owner = workspace

        def fail(**_kwargs):
            raise RuntimeError("storage down")

        monkeypatch.setattr(skills, "publish_skill", fail)

        with pytest.raises(RuntimeError):
            market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)

        assert sqlite_session.scalars(select(Skill).where(Skill.tenant_id == tenant)).all() == []
        assert sqlite_session.scalars(select(SkillMarketInstall)).all() == []

    def test_an_unknown_skill_is_not_found(self, market, workspace):
        tenant, owner = workspace

        with pytest.raises(MarketError) as raised:
            market.install(_caller(tenant, owner), namespace="team", slug="missing", version=None)

        assert raised.value.status == 404

    def test_search_marks_what_is_installed(self, market, hub, workspace):
        tenant, owner = workspace
        hub.add("team", "other", {"0.1.0": {"SKILL.md": skill_md("other")}})
        installed = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)

        page = market.search(_caller(tenant, owner), q="", namespace=None, page=0, size=20)

        by_slug = {item["slug"]: item for item in page["items"]}
        assert by_slug["code-review"]["install"]["skill_id"] == installed["skill_id"]
        assert by_slug["other"]["install"] is None


class TestUpdates:
    def test_check_reports_a_newer_version(self, market, hub, workspace):
        tenant, owner = workspace
        market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)
        hub.add("team", "code-review", {"1.0.0": V1, "1.1.0": V2})

        [check] = market.check_updates(_caller(tenant, owner))

        assert (check["installed_version"], check["latest_version"], check["has_update"]) == ("1.0.0", "1.1.0", True)
        assert check["unavailable"] is False

    def test_a_skill_the_market_does_not_answer_for_is_unavailable(self, market, hub, workspace):
        tenant, owner = workspace
        market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)
        hub.update_results = []

        [check] = market.check_updates(_caller(tenant, owner))

        assert (check["unavailable"], check["has_update"]) == (True, False)

    def test_nothing_installed_asks_the_market_nothing(self, market, hub, workspace):
        tenant, owner = workspace

        assert market.check_updates(_caller(tenant, owner)) == []
        assert not [call for call in hub.calls if call[0] == "check_updates"]

    def test_update_publishes_the_new_version_and_keeps_the_identity(
        self, sqlite_session, market, skills, hub, workspace
    ):
        tenant, owner = workspace
        installed = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)
        hub.add("team", "code-review", {"1.0.0": V1, "1.1.0": V2})

        result = market.update(_caller(tenant, owner), installed["skill_id"], version=None, confirm_overwrite=False)

        assert result["installed_version"] == "1.1.0"
        skill = _skill(sqlite_session, installed["skill_id"])
        assert (skill.name, skill.display_name, skill.description) == (
            "code-review",
            "代码评审",
            "Reviews code, faster.",
        )
        versions = skills.list_versions(tenant_id=tenant, skill_id=skill.id)["data"]
        assert [version["version_name"] for version in versions] == ["1.1.0", "1.0.0"]
        [listed] = market.installs(_caller(tenant, owner))
        assert (listed["installed_version"], listed["locally_modified"]) == ("1.1.0", False)
        assert market.check_updates(_caller(tenant, owner))[0]["has_update"] is False

    def test_local_changes_need_confirmation(self, market, skills, hub, workspace):
        tenant, owner = workspace
        installed = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)
        skills.publish_skill(
            tenant_id=tenant, user_id=owner, skill_id=installed["skill_id"], payload=SkillPublishPayload()
        )
        hub.add("team", "code-review", {"1.0.0": V1, "1.1.0": V2})
        assert market.installs(_caller(tenant, owner))[0]["locally_modified"] is True

        with pytest.raises(MarketError) as raised:
            market.update(_caller(tenant, owner), installed["skill_id"], version=None, confirm_overwrite=False)
        assert (raised.value.code, raised.value.status) == ("local_changes", 409)

        market.update(_caller(tenant, owner), installed["skill_id"], version=None, confirm_overwrite=True)
        assert market.installs(_caller(tenant, owner))[0]["locally_modified"] is False

    def test_someone_without_edit_and_publish_on_the_skill_may_not_update(self, sqlite_session, market, hub, workspace):
        tenant, owner = workspace
        member = make_account(sqlite_session, tenant, role=TenantAccountRole.NORMAL)
        sqlite_session.commit()
        installed = market.install(_caller(tenant, owner), namespace="team", slug="code-review", version=None)
        hub.add("team", "code-review", {"1.0.0": V1, "1.1.0": V2})

        with pytest.raises(MarketError) as raised:
            market.update(_caller(tenant, member), installed["skill_id"], version=None, confirm_overwrite=False)

        assert (raised.value.code, raised.value.status) == ("forbidden", 403)

    def test_a_skill_not_from_the_market_is_not_installed(self, market, skills, workspace):
        tenant, owner = workspace
        created = skills.create_skill(
            tenant_id=tenant, user_id=owner, payload=SkillCreatePayload(name="mine", description="d")
        )

        with pytest.raises(MarketError) as raised:
            market.update(_caller(tenant, owner), str(created["id"]), version=None, confirm_overwrite=False)

        assert (raised.value.code, raised.value.status) == ("not_installed", 404)
