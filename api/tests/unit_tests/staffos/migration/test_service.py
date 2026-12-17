"""Task lifecycle, end to end on skills: export, analyse, import, import again.

Skills are the one resource type whose whole path runs on the unit-test database -- no plugin
daemon, no DSL engine -- so they carry the end-to-end checks: the package round-trips, the second
import of the same package updates what the first created (and backs it up first), and a copy
lands beside it under a free name.
"""

from __future__ import annotations

from datetime import timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from models.account import Account
from models.skill import Skill, SkillDraftFile
from staffos.migration import service as service_module
from staffos.migration.models import (
    MigrationLogLevel,
    MigrationResourceMap,
    MigrationTask,
    MigrationTaskKind,
    MigrationTaskLog,
    MigrationTaskStatus,
)
from staffos.migration.package import ExportVersion, PackageReader
from staffos.migration.service import MigrationError, MigrationService, TaskLog
from tests.unit_tests.staffos.migration.support import (
    BASE_TIME,
    FakeStorage,
    insert,
    make_account,
    make_skill,
    make_tenant,
    new_id,
)


@pytest.fixture
def fake_storage(monkeypatch: pytest.MonkeyPatch) -> FakeStorage:
    fake = FakeStorage()
    monkeypatch.setattr(service_module, "storage", fake)
    return fake


@pytest.fixture
def dispatched(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    calls: list[tuple[str, str]] = []
    monkeypatch.setattr(service_module, "_dispatch", lambda task_id, kind: calls.append((task_id, kind.value)))
    return calls


def _account(session: Session, account_id: str) -> Account:
    account = session.get(Account, account_id)
    assert account is not None
    return account


def _export(session: Session, tenant: str, account_id: str, keys: list[str], storage: FakeStorage) -> bytes:
    task = MigrationService.create_export(
        tenant_id=tenant,
        account=_account(session, account_id),
        keys=keys,
        version=ExportVersion.DRAFT,
        include_secrets=False,
    )
    MigrationService.run_export(task["id"])
    finished = MigrationService.get_task(tenant_id=tenant, task_id=task["id"])
    assert finished["status"] == MigrationTaskStatus.SUCCEEDED.value, finished
    return next(payload for key, payload in storage.files.items() if task["id"] in key)


def _import(session: Session, tenant: str, account_id: str, package: bytes, strategies=None) -> dict:
    analysed = MigrationService.analyze_upload(
        tenant_id=tenant, account=_account(session, account_id), filename="pkg.zip", content=package
    )
    assert analysed["status"] == MigrationTaskStatus.ANALYZED.value
    MigrationService.confirm_import(
        tenant_id=tenant, task_id=analysed["id"], strategies=strategies or {}, publish=False, confirm_overwrite=True
    )
    MigrationService.run_import(analysed["id"])
    return MigrationService.get_task(tenant_id=tenant, task_id=analysed["id"]) | {"analysed": analysed}


def _skills(session: Session, tenant: str) -> list[Skill]:
    session.expire_all()
    return list(session.scalars(select(Skill).where(Skill.tenant_id == tenant).order_by(Skill.name)))


class TestEndToEnd:
    def test_export_then_import_into_another_workspace(
        self, sqlite_session: Session, fake_storage: FakeStorage, dispatched
    ):
        source = make_tenant(sqlite_session, "研发")
        source_admin = make_account(sqlite_session, source)
        skill_id = make_skill(sqlite_session, source)
        target = make_tenant(sqlite_session, "生产")
        target_admin = make_account(sqlite_session, target)
        sqlite_session.commit()

        package = _export(sqlite_session, source, source_admin, [f"skill:{skill_id}"], fake_storage)
        reader = PackageReader.open(package)
        assert [item.key for item in reader.manifest.resources] == [f"skill:{skill_id}"]
        assert reader.manifest.source.tenant_name == "研发"

        first = _import(sqlite_session, target, target_admin, package)

        assert first["status"] == MigrationTaskStatus.SUCCEEDED.value, first
        assert first["counts"]["created"] == 1
        skills = _skills(sqlite_session, target)
        assert [(skill.name, skill.display_name) for skill in skills] == [("expense-helper", "报销助手")]
        lineage = sqlite_session.scalar(select(MigrationResourceMap).where(MigrationResourceMap.tenant_id == target))
        assert lineage is not None
        assert lineage.target_id == skills[0].id
        assert [kind for _task_id, kind in dispatched] == ["export", "import"]

    @pytest.mark.usefixtures("dispatched")
    def test_importing_again_overwrites_in_place_after_a_backup(
        self, sqlite_session: Session, fake_storage: FakeStorage
    ):
        source = make_tenant(sqlite_session)
        source_admin = make_account(sqlite_session, source)
        skill_id = make_skill(sqlite_session, source)
        target = make_tenant(sqlite_session)
        target_admin = make_account(sqlite_session, target)
        sqlite_session.commit()
        package = _export(sqlite_session, source, source_admin, [f"skill:{skill_id}"], fake_storage)
        _import(sqlite_session, target, target_admin, package)
        created = _skills(sqlite_session, target)[0]

        second = _import(sqlite_session, target, target_admin, package)

        resource = second["analysed"]["plan"]["resources"][0]
        assert resource["status"] == "matched"
        assert resource["match"]["by"] == "lineage"
        assert second["counts"]["overwritten"] == 1
        assert second["has_backup"] is True
        assert [skill.id for skill in _skills(sqlite_session, target)] == [created.id]
        backup = PackageReader.open(fake_storage.files[f"staffos/migrations/{target}/{second['id']}/backup.zip"])
        assert [item.id for item in backup.manifest.resources] == [created.id]

    @pytest.mark.usefixtures("dispatched")
    def test_a_copy_lands_beside_the_original_under_a_free_name(
        self, sqlite_session: Session, fake_storage: FakeStorage
    ):
        source = make_tenant(sqlite_session)
        source_admin = make_account(sqlite_session, source)
        skill_id = make_skill(sqlite_session, source)
        target = make_tenant(sqlite_session)
        target_admin = make_account(sqlite_session, target)
        make_skill(sqlite_session, target)
        sqlite_session.commit()
        package = _export(sqlite_session, source, source_admin, [f"skill:{skill_id}"], fake_storage)

        result = _import(sqlite_session, target, target_admin, package, strategies={f"skill:{skill_id}": "copy"})

        assert result["counts"]["copied"] == 1
        skills = _skills(sqlite_session, target)
        assert [skill.name for skill in skills] == ["expense-helper", "expense-helper-copy"]
        copy = skills[1]
        skill_md = sqlite_session.scalar(
            select(SkillDraftFile).where(SkillDraftFile.skill_id == copy.id, SkillDraftFile.path == "SKILL.md")
        )
        # The copy's own SKILL.md names the copy, or publishing it would rename it back.
        assert skill_md is not None
        assert "name: expense-helper-copy" in (skill_md.content_text or "")


class TestTaskLifecycle:
    def _task(self, session: Session, tenant: str, **values) -> str:
        task_id = new_id()
        insert(
            session,
            MigrationTask,
            id=task_id,
            tenant_id=tenant,
            kind=values.pop("kind", MigrationTaskKind.IMPORT),
            status=values.pop("status", MigrationTaskStatus.ANALYZED),
            title="t",
            progress=0,
            log_seq=0,
            created_at=BASE_TIME,
            updated_at=values.pop("updated_at", BASE_TIME),
            **values,
        )
        session.commit()
        return task_id

    def test_log_lines_are_numbered_and_paged(self, sqlite_session: Session):
        tenant = make_tenant(sqlite_session)
        task_id = self._task(sqlite_session, tenant)
        log = TaskLog(task_id)

        for index in range(3):
            log(MigrationLogLevel.INFO, f"第 {index + 1} 行", None)

        first = MigrationService.list_logs(tenant_id=tenant, task_id=task_id, after=0, limit=2)
        rest = MigrationService.list_logs(tenant_id=tenant, task_id=task_id, after=first["last_seq"], limit=2)
        assert [line["seq"] for line in first["data"]] == [1, 2]
        assert first["has_more"] is True
        assert [line["message"] for line in rest["data"]] == ["第 3 行"]

    def test_a_running_task_nobody_touches_is_failed_on_read(self, sqlite_session: Session):
        tenant = make_tenant(sqlite_session)
        task_id = self._task(
            sqlite_session,
            tenant,
            status=MigrationTaskStatus.RUNNING,
            updated_at=BASE_TIME - timedelta(days=1),
        )

        task = MigrationService.get_task(tenant_id=tenant, task_id=task_id)

        assert task["status"] == MigrationTaskStatus.FAILED.value
        assert task["error"]

    def test_only_one_import_runs_per_workspace(self, sqlite_session: Session, dispatched):
        tenant = make_tenant(sqlite_session)
        self._task(sqlite_session, tenant, status=MigrationTaskStatus.RUNNING, updated_at=BASE_TIME)
        waiting = self._task(sqlite_session, tenant, plan={"resources": []})

        with pytest.raises(MigrationError) as caught:
            MigrationService.confirm_import(tenant_id=tenant, task_id=waiting, strategies={}, publish=True)

        assert caught.value.code == "import_in_progress"
        assert dispatched == []

    def test_strategies_for_resources_not_in_the_plan_are_dropped(self, sqlite_session: Session, dispatched):
        tenant = make_tenant(sqlite_session)
        task_id = self._task(sqlite_session, tenant, plan={"resources": [{"key": "skill:a"}]})

        confirmed = MigrationService.confirm_import(
            tenant_id=tenant, task_id=task_id, strategies={"skill:a": "skip", "app:other": "overwrite"}, publish=True
        )

        assert confirmed["options"]["strategies"] == {"skill:a": "skip"}
        assert dispatched == [(task_id, "import")]

    def test_tasks_are_scoped_to_their_workspace(self, sqlite_session: Session):
        tenant = make_tenant(sqlite_session)
        task_id = self._task(sqlite_session, tenant)

        with pytest.raises(MigrationError) as caught:
            MigrationService.get_task(tenant_id=make_tenant(sqlite_session), task_id=task_id)

        assert caught.value.status == 404

    def test_an_upload_that_is_not_a_package_creates_no_task(self, sqlite_session: Session, fake_storage):
        tenant = make_tenant(sqlite_session)
        account_id = make_account(sqlite_session, tenant)
        sqlite_session.commit()

        with pytest.raises(MigrationError) as caught:
            MigrationService.analyze_upload(
                tenant_id=tenant, account=_account(sqlite_session, account_id), filename="x.zip", content=b"nope"
            )

        assert caught.value.code == "not_a_zip"
        assert sqlite_session.scalar(select(MigrationTask)) is None
        assert fake_storage.files == {}

    def test_deleting_a_finished_task_removes_its_files_and_log(self, sqlite_session: Session, fake_storage):
        tenant = make_tenant(sqlite_session)
        task_id = self._task(
            sqlite_session, tenant, status=MigrationTaskStatus.SUCCEEDED, package_key="k1", backup_key="k2"
        )
        fake_storage.files.update({"k1": b"1", "k2": b"2"})
        TaskLog(task_id)(MigrationLogLevel.INFO, "done", None)

        MigrationService.delete_task(tenant_id=tenant, task_id=task_id)

        assert fake_storage.files == {}
        sqlite_session.expire_all()
        assert sqlite_session.scalar(select(MigrationTaskLog)) is None
