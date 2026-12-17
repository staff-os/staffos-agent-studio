"""Re-importing the same object updates it -- after confirmation -- without unwiring it.

Three promises an overwrite makes. The object is recognised as the same one however the package
travelled (an origin carried from hop to hop, not just the last hop's ids). Nothing is updated in
place unless somebody ticked the box. And what keeps the existing resource working -- secrets,
credentials, knowledge bases the package cannot point at -- survives the update.
"""

from __future__ import annotations

import pytest
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from models.account import Account
from models.skill import Skill
from staffos.migration import service as service_module
from staffos.migration.carryover import carry_over, keep_target_datasets
from staffos.migration.matching import Matcher
from staffos.migration.models import MigrationResourceMap
from staffos.migration.package import ExportVersion, PackageReader, PackageResource, ResourceOrigin, ResourceType
from staffos.migration.service import MigrationError, MigrationService
from tests.unit_tests.staffos.migration.support import (
    BASE_TIME,
    FakeStorage,
    insert,
    make_account,
    make_skill,
    make_tenant,
    new_id,
)


class TestCarryOver:
    def test_a_blank_secret_variable_keeps_the_value_it_has_here(self):
        incoming = {"environment_variables": [{"name": "API_KEY", "value_type": "secret", "value": ""}]}
        current = {"environment_variables": [{"name": "API_KEY", "value_type": "secret", "value": "sk-live"}]}

        assert carry_over(incoming, current) == 1
        assert incoming["environment_variables"][0]["value"] == "sk-live"

    def test_a_tool_node_gets_its_credential_back_by_node_id_not_by_position(self):
        incoming = {
            "graph": {
                "nodes": [
                    {"id": "new", "data": {"type": "tool", "provider_id": "p"}},
                    {"id": "search", "data": {"type": "tool", "provider_id": "p"}},
                ]
            }
        }
        current = {"graph": {"nodes": [{"id": "search", "data": {"type": "tool", "credential_id": "cred-1"}}]}}

        carry_over(incoming, current)

        nodes = {node["id"]: node["data"] for node in incoming["graph"]["nodes"]}
        assert nodes["search"]["credential_id"] == "cred-1"
        assert "credential_id" not in nodes["new"]

    def test_an_agent_keeps_its_model_and_tool_authorisation(self):
        incoming = {
            "model": {"provider": "openai", "model": "gpt", "credential_ref": None},
            "tools": {
                "dify_tools": [
                    {
                        "provider_id": "search",
                        "tool_name": "web",
                        "credential_type": "unauthorized",
                        "credential_ref": None,
                    }
                ]
            },
            "env": {"secret_refs": [{"name": "TOKEN"}]},
        }
        current = {
            "model": {"provider": "openai", "model": "gpt", "credential_ref": {"id": "m1"}},
            "tools": {
                "dify_tools": [
                    {"provider_id": "search", "tool_name": "web", "credential_type": "api-key", "credential_ref": "c1"}
                ]
            },
            "env": {"secret_refs": [{"name": "TOKEN", "secret_id": "s1"}]},
        }

        carry_over(incoming, current)

        tool = incoming["tools"]["dify_tools"][0]
        assert incoming["model"]["credential_ref"] == {"id": "m1"}
        assert (tool["credential_type"], tool["credential_ref"]) == ("api-key", "c1")
        assert incoming["env"]["secret_refs"][0]["secret_id"] == "s1"

    def test_what_the_package_does_carry_wins_and_nothing_else_is_touched(self):
        incoming = {"credential_id": "from-package", "prompt": "", "environment_variables": []}
        current = {"credential_id": "here", "prompt": "old prompt", "environment_variables": [{"name": "X"}]}

        carry_over(incoming, current)

        assert incoming == {"credential_id": "from-package", "prompt": "", "environment_variables": []}

    def test_a_knowledge_base_with_no_counterpart_here_keeps_the_one_the_node_had(self):
        incoming = {"nodes": [{"id": "kr", "data": {"dataset_ids": ["matched", "encrypted-unknown"]}}]}
        current = {"nodes": [{"id": "kr", "data": {"dataset_ids": ["old-here"]}}]}

        kept = keep_target_datasets(incoming, current, known={"matched", "old-here"})

        assert kept == 1
        assert incoming["nodes"][0]["data"]["dataset_ids"] == ["matched", "old-here"]

    def test_fully_matched_knowledge_bases_are_the_package_s(self):
        incoming = {"dataset_ids": ["a"]}

        assert keep_target_datasets(incoming, {"dataset_ids": ["b"]}, known={"a", "b"}) == 0
        assert incoming == {"dataset_ids": ["a"]}


def _skill_resource(resource_id: str, *, origin: ResourceOrigin | None = None) -> PackageResource:
    return PackageResource(
        key=f"skill:{resource_id}",
        type=ResourceType.SKILL,
        id=resource_id,
        name="完全不同的名字",
        selected=True,
        origin=origin,
        meta={"name": "renamed-elsewhere"},
    )


class TestOriginIdentity:
    def test_a_package_two_hops_away_is_recognised_through_the_origin(self, sqlite_session: Session):
        # A -> B gave the skill a fresh id in B; then B's copy was imported into C. Now A's own
        # package arrives in C: no id in it was ever seen by C, and the name differs too.
        a, b, c = new_id(), new_id(), new_id()
        id_a, id_b = new_id(), new_id()
        id_c = make_skill(sqlite_session, c, name="in-c")
        insert(
            sqlite_session,
            MigrationResourceMap,
            id=new_id(),
            tenant_id=c,
            resource_type="skill",
            source_tenant_id=b,
            source_id=id_b,
            target_id=id_c,
            origin_tenant_id=a,
            origin_id=id_a,
            created_at=BASE_TIME,
            updated_at=BASE_TIME,
        )
        sqlite_session.commit()

        match = Matcher(sqlite_session, tenant_id=c, source_tenant_id=a).match(_skill_resource(id_a))

        assert match is not None
        assert (match.by, match.target_id) == ("lineage", id_c)

    def test_a_package_coming_home_matches_the_original(self, sqlite_session: Session):
        home = make_tenant(sqlite_session)
        original = make_skill(sqlite_session, home, name="original")
        sqlite_session.commit()

        resource = _skill_resource(new_id(), origin=ResourceOrigin(tenant_id=home, id=original))
        match = Matcher(sqlite_session, tenant_id=home, source_tenant_id=new_id()).match(resource)

        assert match is not None
        assert (match.by, match.target_id) == ("lineage", original)


@pytest.fixture
def fake_storage(monkeypatch: pytest.MonkeyPatch) -> FakeStorage:
    fake = FakeStorage()
    monkeypatch.setattr(service_module, "storage", fake)
    monkeypatch.setattr(service_module, "_dispatch", lambda _task_id, _kind: None)
    return fake


def _account(session: Session, account_id: str) -> Account:
    account = session.get(Account, account_id)
    assert account is not None
    return account


def _export(session: Session, tenant: str, admin: str, keys: list[str], storage: FakeStorage) -> bytes:
    task = MigrationService.create_export(
        tenant_id=tenant,
        account=_account(session, admin),
        keys=keys,
        version=ExportVersion.DRAFT,
        include_secrets=False,
    )
    MigrationService.run_export(task["id"])
    return next(payload for key, payload in storage.files.items() if task["id"] in key and key.endswith(".zip"))


def _analyse(session: Session, tenant: str, admin: str, package: bytes) -> dict:
    return MigrationService.analyze_upload(
        tenant_id=tenant, account=_account(session, admin), filename="pkg.zip", content=package
    )


class TestRepeatedImports:
    def test_overwriting_needs_the_box_ticked_and_then_updates_in_place(
        self, sqlite_session: Session, fake_storage: FakeStorage
    ):
        source, target = make_tenant(sqlite_session), make_tenant(sqlite_session)
        source_admin, target_admin = make_account(sqlite_session, source), make_account(sqlite_session, target)
        skill_id = make_skill(sqlite_session, source)
        sqlite_session.commit()
        package = _export(sqlite_session, source, source_admin, [f"skill:{skill_id}"], fake_storage)
        first = _analyse(sqlite_session, target, target_admin, package)
        MigrationService.confirm_import(tenant_id=target, task_id=first["id"], strategies={}, publish=False)
        MigrationService.run_import(first["id"])

        again = _analyse(sqlite_session, target, target_admin, package)
        assert again["plan"]["resources"][0]["suggested"] == "overwrite"
        with pytest.raises(MigrationError) as caught:
            MigrationService.confirm_import(tenant_id=target, task_id=again["id"], strategies={}, publish=False)
        assert caught.value.code == "overwrite_not_confirmed"

        MigrationService.confirm_import(
            tenant_id=target, task_id=again["id"], strategies={}, publish=False, confirm_overwrite=True
        )
        MigrationService.run_import(again["id"])

        result = MigrationService.get_task(tenant_id=target, task_id=again["id"])
        assert result["counts"]["overwritten"] == 1
        sqlite_session.expire_all()
        assert len(list(sqlite_session.scalars(select(Skill).where(Skill.tenant_id == target)))) == 1

    def test_the_confirmation_is_for_the_resource_the_plan_showed(
        self, sqlite_session: Session, fake_storage: FakeStorage
    ):
        source, target = make_tenant(sqlite_session), make_tenant(sqlite_session)
        source_admin, target_admin = make_account(sqlite_session, source), make_account(sqlite_session, target)
        skill_id = make_skill(sqlite_session, source)
        shown = make_skill(sqlite_session, target)
        sqlite_session.commit()
        package = _export(sqlite_session, source, source_admin, [f"skill:{skill_id}"], fake_storage)
        task = _analyse(sqlite_session, target, target_admin, package)
        assert task["plan"]["resources"][0]["match"]["target_id"] == shown
        MigrationService.confirm_import(
            tenant_id=target, task_id=task["id"], strategies={}, publish=False, confirm_overwrite=True
        )
        # Before the import runs, the name comes to belong to another skill.
        sqlite_session.execute(update(Skill).where(Skill.id == shown).values(name="renamed-meanwhile"))
        make_skill(sqlite_session, target)
        sqlite_session.commit()

        MigrationService.run_import(task["id"])

        counts = MigrationService.get_task(tenant_id=target, task_id=task["id"])["counts"]
        assert (counts["overwritten"], counts["copied"]) == (0, 1)

    def test_the_origin_travels_with_a_re_export(self, sqlite_session: Session, fake_storage: FakeStorage):
        a, b = make_tenant(sqlite_session), make_tenant(sqlite_session)
        admin_a, admin_b = make_account(sqlite_session, a), make_account(sqlite_session, b)
        skill_a = make_skill(sqlite_session, a)
        sqlite_session.commit()
        from_a = _export(sqlite_session, a, admin_a, [f"skill:{skill_a}"], fake_storage)
        assert PackageReader.open(from_a).manifest.resources[0].origin == ResourceOrigin(tenant_id=a, id=skill_a)

        imported = _analyse(sqlite_session, b, admin_b, from_a)
        MigrationService.confirm_import(tenant_id=b, task_id=imported["id"], strategies={}, publish=False)
        MigrationService.run_import(imported["id"])
        sqlite_session.expire_all()
        skill_b = sqlite_session.scalar(select(Skill.id).where(Skill.tenant_id == b))
        assert skill_b is not None
        assert skill_b != skill_a

        from_b = _export(sqlite_session, b, admin_b, [f"skill:{skill_b}"], fake_storage)
        resource = PackageReader.open(from_b).manifest.resources[0]
        assert (resource.id, resource.origin) == (skill_b, ResourceOrigin(tenant_id=a, id=skill_a))

        # Back in A, B's copy is the skill A already has.
        home = _analyse(sqlite_session, a, admin_a, from_b)
        planned = home["plan"]["resources"][0]
        assert (planned["status"], planned["match"]["target_id"]) == ("matched", skill_a)


def _copy(session: Session, tenant: str, admin: str, package: bytes, key: str) -> None:
    task = _analyse(session, tenant, admin, package)
    MigrationService.confirm_import(tenant_id=tenant, task_id=task["id"], strategies={key: "copy"}, publish=False)
    MigrationService.run_import(task["id"])
    session.expire_all()


def _origin_of(package: bytes) -> ResourceOrigin | None:
    return PackageReader.open(package).manifest.resources[0].origin


def _record(session: Session, tenant: str, *, source_id: str, target_id: str, origin_id: str | None = None) -> None:
    insert(
        session,
        MigrationResourceMap,
        id=new_id(),
        tenant_id=tenant,
        resource_type="skill",
        source_tenant_id=tenant,
        source_id=source_id,
        target_id=target_id,
        origin_tenant_id=tenant if origin_id else None,
        origin_id=origin_id,
        created_at=BASE_TIME,
        updated_at=BASE_TIME,
    )


class TestCopies:
    """A copy made next to the same object is a new object; it never takes the original's place."""

    def test_in_the_same_workspace_the_original_and_its_copy_each_stay_themselves(
        self, sqlite_session: Session, fake_storage: FakeStorage
    ):
        home = make_tenant(sqlite_session)
        admin = make_account(sqlite_session, home)
        original = make_skill(sqlite_session, home)
        sqlite_session.commit()
        package = _export(sqlite_session, home, admin, [f"skill:{original}"], fake_storage)
        _copy(sqlite_session, home, admin, package, f"skill:{original}")
        copy_id = sqlite_session.scalar(select(Skill.id).where(Skill.tenant_id == home, Skill.id != original))
        assert copy_id is not None

        planned = _analyse(sqlite_session, home, admin, package)["plan"]["resources"][0]
        assert (planned["match"]["by"], planned["match"]["target_id"]) == ("id", original)

        from_copy = _export(sqlite_session, home, admin, [f"skill:{copy_id}"], fake_storage)
        assert _origin_of(from_copy) == ResourceOrigin(tenant_id=home, id=copy_id)
        planned = _analyse(sqlite_session, home, admin, from_copy)["plan"]["resources"][0]
        assert (planned["match"]["by"], planned["match"]["target_id"]) == ("id", copy_id)

    def test_a_deliberate_copy_elsewhere_leaves_the_counterpart_in_place(
        self, sqlite_session: Session, fake_storage: FakeStorage
    ):
        a, b = make_tenant(sqlite_session), make_tenant(sqlite_session)
        admin_a, admin_b = make_account(sqlite_session, a), make_account(sqlite_session, b)
        skill = make_skill(sqlite_session, a)
        sqlite_session.commit()
        package = _export(sqlite_session, a, admin_a, [f"skill:{skill}"], fake_storage)
        first = _analyse(sqlite_session, b, admin_b, package)
        MigrationService.confirm_import(tenant_id=b, task_id=first["id"], strategies={}, publish=False)
        MigrationService.run_import(first["id"])
        sqlite_session.expire_all()
        counterpart = sqlite_session.scalar(select(Skill.id).where(Skill.tenant_id == b))

        _copy(sqlite_session, b, admin_b, package, f"skill:{skill}")

        assert len(list(sqlite_session.scalars(select(Skill.id).where(Skill.tenant_id == b)))) == 2
        planned = _analyse(sqlite_session, b, admin_b, package)["plan"]["resources"][0]
        assert (planned["match"]["by"], planned["match"]["target_id"]) == ("lineage", counterpart)

    def test_a_copy_recorded_by_an_earlier_version_is_still_told_apart(
        self, sqlite_session: Session, fake_storage: FakeStorage
    ):
        # Before revision 3f8d2b6c9a17 a copy was recorded like any import: original -> copy.
        home = make_tenant(sqlite_session)
        admin = make_account(sqlite_session, home)
        original = make_skill(sqlite_session, home)
        copy_id = make_skill(sqlite_session, home, name="expense-helper-copy", display="报销助手（副本）")
        _record(sqlite_session, home, source_id=original, target_id=copy_id)
        sqlite_session.commit()

        package = _export(sqlite_session, home, admin, [f"skill:{original}"], fake_storage)
        planned = _analyse(sqlite_session, home, admin, package)["plan"]["resources"][0]
        assert planned["match"]["target_id"] == original
        from_copy = _export(sqlite_session, home, admin, [f"skill:{copy_id}"], fake_storage)
        assert _origin_of(from_copy) == ResourceOrigin(tenant_id=home, id=copy_id)

    def test_a_restore_after_the_original_was_deleted_carries_its_identity_on(
        self, sqlite_session: Session, fake_storage: FakeStorage
    ):
        home = make_tenant(sqlite_session)
        admin = make_account(sqlite_session, home)
        deleted, restored = new_id(), make_skill(sqlite_session, home)
        _record(sqlite_session, home, source_id=deleted, target_id=restored, origin_id=deleted)
        sqlite_session.commit()

        package = _export(sqlite_session, home, admin, [f"skill:{restored}"], fake_storage)

        assert _origin_of(package) == ResourceOrigin(tenant_id=home, id=deleted)
