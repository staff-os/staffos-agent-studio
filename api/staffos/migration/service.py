"""Task lifecycle for resource migration: what the endpoints call, and what the worker runs.

An export is one step: queue it, and the worker builds and stores the package. An import is two:
the upload is analysed in the request -- reading a manifest and running a few lookups is quick,
and the person needs the answer before they can decide anything -- and only the confirmed import
is queued. Between the two the task sits in ``analyzed`` with its package already in storage, so
confirming does not upload anything again.

Every log line is committed on its own as it is written. That is what lets the console follow a
running task by polling, and what leaves a readable log behind a worker that died mid-run.

A worker that dies leaves its task in ``running`` with nobody to finish it. Each log line touches
the task row, so a running task whose row has not changed for ``STALE_AFTER`` is taken to have
lost its worker and is marked failed the next time anyone reads it. Nothing schedules that sweep:
the only people who care whether a task is stuck are the ones looking at it.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any
from urllib.parse import urlparse

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.db.session_factory import session_factory
from core.helper import encrypter
from extensions.ext_storage import storage
from libs.datetime_utils import naive_utc_now
from models.account import Account

from .catalog import SourceCatalog
from .exporter import Exporter
from .importer import ImportAbortedError, Importer, ImportOptions
from .matching import OVERWRITE
from .models import (
    FINISHED_STATUSES,
    MigrationLogLevel,
    MigrationTask,
    MigrationTaskKind,
    MigrationTaskLog,
    MigrationTaskStatus,
)
from .package import SELECTABLE_TYPES, ExportVersion, PackageError, PackageReader, split_key
from .planner import analyze

logger = logging.getLogger(__name__)

STORAGE_PREFIX = "staffos/migrations"
STALE_AFTER = timedelta(minutes=30)
MAX_SELECTION = 500


class MigrationError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _storage_key(tenant_id: str, task_id: str, name: str) -> str:
    return f"{STORAGE_PREFIX}/{tenant_id}/{task_id}/{name}"


def _ts(value: Any) -> int | None:
    return int(value.timestamp()) if value is not None else None


def serialize_task(task: MigrationTask, *, account_names: dict[str, str] | None = None, full: bool = False) -> dict:
    data: dict[str, Any] = {
        "id": task.id,
        "kind": task.kind.value,
        "status": task.status.value,
        "title": task.title,
        "created_by": task.created_by,
        "created_by_name": (account_names or {}).get(task.created_by or "", ""),
        "progress": task.progress,
        "package_name": task.package_name,
        "package_size": task.package_size,
        "has_package": bool(task.package_key),
        "has_backup": bool(task.backup_key),
        "backup_size": task.backup_size,
        "error": task.error,
        "counts": (task.summary or {}).get("counts"),
        "created_at": _ts(task.created_at),
        "started_at": _ts(task.started_at),
        "finished_at": _ts(task.finished_at),
    }
    if full:
        # Settings hold what was typed in for MCP servers -- URLs and header values, encrypted.
        # The console never needs them back; which resources had some is enough.
        options = dict(task.options or {})
        if "settings" in options:
            options["settings"] = sorted(options["settings"])
        data["options"] = options
        data["plan"] = task.plan or {}
        data["summary"] = task.summary or {}
    return data


class TaskLog:
    """Appends numbered log lines to one task, each in its own committed transaction."""

    def __init__(self, task_id: str) -> None:
        self._task_id = task_id

    def __call__(self, level: MigrationLogLevel, message: str, resource_key: str | None = None) -> None:
        try:
            with session_factory.create_session() as session:
                task = session.scalar(select(MigrationTask).where(MigrationTask.id == self._task_id).with_for_update())
                if task is None:
                    return
                seq = task.log_seq + 1
                task.log_seq = seq
                task.updated_at = naive_utc_now()
                session.add(
                    MigrationTaskLog(
                        task_id=self._task_id, seq=seq, level=level, message=message[:4000], resource_key=resource_key
                    )
                )
                session.commit()
        except Exception:
            # Losing one log line must never be what fails a migration.
            logger.exception("resource migration: cannot write a log line for task %s", self._task_id)

    def progress(self, value: int) -> None:
        with session_factory.create_session() as session:
            task = session.get(MigrationTask, self._task_id)
            if task is not None and value > task.progress:
                task.progress = min(value, 99)
                task.updated_at = naive_utc_now()
                session.commit()


class MigrationService:
    # -- the source side --------------------------------------------------------------------------

    @staticmethod
    def resource_tree(*, tenant_id: str, version: ExportVersion) -> dict[str, Any]:
        with session_factory.create_session() as session:
            return SourceCatalog(session, tenant_id=tenant_id, version=version).list_tree()

    @staticmethod
    def resolve(
        *, tenant_id: str, keys: list[str], version: ExportVersion, include_datasets: bool = False
    ) -> dict[str, Any]:
        if len(keys) > MAX_SELECTION:
            raise MigrationError("selection_too_large", f"一次最多导出 {MAX_SELECTION} 个资源")
        with session_factory.create_session() as session:
            catalog = SourceCatalog(session, tenant_id=tenant_id, version=version, include_datasets=include_datasets)
            return catalog.resolve(keys).to_dict()

    # -- reading ----------------------------------------------------------------------------------

    @staticmethod
    def list_tasks(*, tenant_id: str, page: int, limit: int, kind: str | None) -> dict[str, Any]:
        with session_factory.create_session() as session:
            stmt = select(MigrationTask).where(MigrationTask.tenant_id == tenant_id)
            if kind in (MigrationTaskKind.EXPORT.value, MigrationTaskKind.IMPORT.value):
                stmt = stmt.where(MigrationTask.kind == MigrationTaskKind(kind))
            total = session.scalar(select(func.count()).select_from(stmt.subquery())) or 0
            tasks = list(
                session.scalars(stmt.order_by(MigrationTask.created_at.desc()).offset((page - 1) * limit).limit(limit))
            )
            for task in tasks:
                _expire_if_stale(session, task)
            names = _account_names(session, [task.created_by for task in tasks])
            return {
                "data": [serialize_task(task, account_names=names) for task in tasks],
                "total": total,
                "page": page,
                "limit": limit,
                "has_more": page * limit < total,
            }

    @staticmethod
    def get_task(*, tenant_id: str, task_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            task = _require_task(session, tenant_id, task_id)
            _expire_if_stale(session, task)
            return serialize_task(task, account_names=_account_names(session, [task.created_by]), full=True)

    @staticmethod
    def list_logs(*, tenant_id: str, task_id: str, after: int, limit: int) -> dict[str, Any]:
        with session_factory.create_session() as session:
            task = _require_task(session, tenant_id, task_id)
            rows = list(
                session.scalars(
                    select(MigrationTaskLog)
                    .where(MigrationTaskLog.task_id == task.id, MigrationTaskLog.seq > after)
                    .order_by(MigrationTaskLog.seq)
                    .limit(limit)
                )
            )
            return {
                "data": [
                    {
                        "seq": row.seq,
                        "level": row.level.value,
                        "message": row.message,
                        "resource_key": row.resource_key,
                        "created_at": _ts(row.created_at),
                    }
                    for row in rows
                ],
                "status": task.status.value,
                "progress": task.progress,
                "last_seq": rows[-1].seq if rows else after,
                "has_more": len(rows) == limit,
            }

    @staticmethod
    def open_file(*, tenant_id: str, task_id: str, which: str) -> tuple[str, bytes]:
        with session_factory.create_session() as session:
            task = _require_task(session, tenant_id, task_id)
            key = task.backup_key if which == "backup" else task.package_key
            if not key:
                raise MigrationError("file_not_found", "该任务没有可下载的文件", 404)
            if which == "backup":
                name = f"backup-before-{task.id[:8]}.zip"
            else:
                name = task.package_name or f"{task.id}.zip"
        try:
            return name, storage.load_once(key)
        except Exception as exc:
            raise MigrationError("file_not_found", "文件已不在存储中", 404) from exc

    # -- export -----------------------------------------------------------------------------------

    @staticmethod
    def create_export(
        *,
        tenant_id: str,
        account: Account,
        keys: list[str],
        version: ExportVersion,
        include_secrets: bool,
        include_datasets: bool = False,
    ) -> dict[str, Any]:
        selection = list(dict.fromkeys(keys))
        if not selection:
            raise MigrationError("empty_selection", "请至少选择一个资源")
        if len(selection) > MAX_SELECTION:
            raise MigrationError("selection_too_large", f"一次最多导出 {MAX_SELECTION} 个资源")
        for key in selection:
            try:
                resource_type, _ = split_key(key)
            except ValueError as exc:
                raise MigrationError("invalid_key", f"无法识别的资源 {key}") from exc
            if resource_type not in SELECTABLE_TYPES:
                raise MigrationError("invalid_key", f"资源 {key} 不能直接导出")
        with session_factory.create_session() as session:
            task = MigrationTask(
                tenant_id=tenant_id,
                kind=MigrationTaskKind.EXPORT,
                status=MigrationTaskStatus.PENDING,
                title=f"导出 {len(selection)} 个资源",
                created_by=account.id,
                options={
                    "keys": selection,
                    "version": version.value,
                    "include_secrets": include_secrets,
                    "include_datasets": include_datasets,
                },
            )
            session.add(task)
            session.commit()
            data = serialize_task(task, account_names={account.id: account.name}, full=True)
        _dispatch(task.id, MigrationTaskKind.EXPORT)
        return data

    @staticmethod
    def run_export(task_id: str) -> None:
        log = TaskLog(task_id)
        task = _claim(task_id)
        if task is None:
            return
        options = task.options or {}
        try:
            with session_factory.create_session() as session:
                account = session.get(Account, task.created_by) if task.created_by else None
                exported_by = account.email if account else ""
            exporter = Exporter(
                tenant_id=task.tenant_id,
                version=ExportVersion(options.get("version") or ExportVersion.PUBLISHED.value),
                include_secrets=bool(options.get("include_secrets")),
                include_datasets=bool(options.get("include_datasets")),
                log=log,
                progress=log.progress,
            )
            if options.get("include_secrets"):
                log(MigrationLogLevel.WARNING, "本次导出可包含应用 API Key 等明文凭据，请妥善保管迁移包", None)
            result = exporter.export(options.get("keys") or [], exported_by=exported_by)
            name = f"resource-migration-{naive_utc_now().strftime('%Y%m%d-%H%M%S')}.zip"
            key = _storage_key(task.tenant_id, task.id, name)
            storage.save(key, result.payload)
            exported = len(result.manifest.resources)
            failed = len(result.failed)
            status = (
                MigrationTaskStatus.SUCCEEDED
                if not failed and exported
                else (MigrationTaskStatus.PARTIAL if exported else MigrationTaskStatus.FAILED)
            )
            summary = {
                "counts": {
                    "total": exported + failed,
                    "exported": exported,
                    "failed": failed,
                    "files": len(result.manifest.files),
                },
                "resources": [
                    {"key": item.key, "type": item.type.value, "name": item.name, "selected": item.selected}
                    for item in result.manifest.resources
                ],
                "failed": result.failed,
            }
            log(
                MigrationLogLevel.INFO if status == MigrationTaskStatus.SUCCEEDED else MigrationLogLevel.WARNING,
                f"导出完成：{exported} 个资源打包成功" + (f"，{failed} 个失败" if failed else ""),
                None,
            )
            _finish(
                task_id,
                status,
                plan=result.plan,
                summary=summary,
                package_key=key,
                package_name=name,
                package_size=len(result.payload),
                error=None if status != MigrationTaskStatus.FAILED else "没有资源导出成功",
            )
        except Exception as exc:
            logger.exception("resource migration: export task %s failed", task_id)
            log(MigrationLogLevel.ERROR, f"导出失败：{exc}", None)
            _finish(task_id, MigrationTaskStatus.FAILED, error=str(exc))

    # -- import -----------------------------------------------------------------------------------

    @staticmethod
    def analyze_upload(*, tenant_id: str, account: Account, filename: str, content: bytes) -> dict[str, Any]:
        try:
            reader = PackageReader.open(content)
        except PackageError as exc:
            raise MigrationError(exc.code, exc.message) from exc
        with session_factory.create_session() as session:
            plan = analyze(session, tenant_id=tenant_id, manifest=reader.manifest)
            task = MigrationTask(
                tenant_id=tenant_id,
                kind=MigrationTaskKind.IMPORT,
                status=MigrationTaskStatus.ANALYZED,
                title=f"导入 {filename}"[:255],
                created_by=account.id,
                plan=plan,
                package_name=filename[:255],
                package_size=len(content),
            )
            session.add(task)
            session.flush()
            task.package_key = _storage_key(tenant_id, task.id, "upload.zip")
            storage.save(task.package_key, content)
            session.commit()
            return serialize_task(task, account_names={account.id: account.name}, full=True)

    @staticmethod
    def confirm_import(
        *,
        tenant_id: str,
        task_id: str,
        strategies: dict[str, str],
        publish: bool,
        confirm_overwrite: bool = False,
        settings: dict[str, dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with session_factory.create_session() as session:
            task = _require_task(session, tenant_id, task_id, for_update=True)
            if task.kind != MigrationTaskKind.IMPORT or task.status != MigrationTaskStatus.ANALYZED:
                raise MigrationError("invalid_state", "该任务不是待确认的导入", 409)
            busy = session.scalar(
                select(MigrationTask.id).where(
                    MigrationTask.tenant_id == tenant_id,
                    MigrationTask.kind == MigrationTaskKind.IMPORT,
                    MigrationTask.status.in_([MigrationTaskStatus.PENDING, MigrationTaskStatus.RUNNING]),
                    MigrationTask.id != task.id,
                )
            )
            if busy:
                # Two imports writing the same workspace at once would each match against a state
                # the other is changing underneath it.
                raise MigrationError("import_in_progress", "当前工作空间已有导入任务在执行，请等待其完成", 409)
            planned = {item["key"]: item for item in (task.plan or {}).get("resources", [])}
            chosen = {key: value for key, value in strategies.items() if key in planned}
            overwriting = {
                key: item
                for key, item in planned.items()
                if chosen.get(key, item.get("suggested")) == OVERWRITE and OVERWRITE in item.get("allowed", [])
            }
            if overwriting and not confirm_overwrite:
                # Updating resources in place is the one thing an import cannot take back on its own
                # (the backup can, by hand), so it is never the result of a default left untouched.
                names = [item["name"] for item in overwriting.values()]
                raise MigrationError(
                    "overwrite_not_confirmed",
                    f"将覆盖 {len(names)} 项已有资源（{'、'.join(names[:5])}"
                    f"{' 等' if len(names) > 5 else ''}），请勾选确认后再开始导入",
                    400,
                )
            task.options = {
                "strategies": chosen,
                "publish": publish,
                # What was confirmed is each resource *and* the one the plan showed it overwriting:
                # the run matches again, and a target that changed meanwhile was never agreed to.
                "confirmed_overwrites": {
                    key: (item.get("match") or {}).get("target_id") for key, item in overwriting.items()
                },
                "settings": _seal_settings(tenant_id, planned, settings or {}),
            }
            task.status = MigrationTaskStatus.PENDING
            session.commit()
            data = serialize_task(task, full=True)
        _dispatch(task_id, MigrationTaskKind.IMPORT)
        return data

    @staticmethod
    def run_import(task_id: str) -> None:
        log = TaskLog(task_id)
        task = _claim(task_id)
        if task is None:
            return
        options = task.options or {}

        def keep_backup(payload: bytes) -> None:
            key = _storage_key(task.tenant_id, task.id, "backup.zip")
            storage.save(key, payload)
            with session_factory.create_session() as session:
                row = session.get(MigrationTask, task.id)
                if row is not None:
                    row.backup_key, row.backup_size = key, len(payload)
                    session.commit()

        try:
            reader = PackageReader.open(storage.load_once(str(task.package_key)))
            importer = Importer(
                tenant_id=task.tenant_id,
                account_id=str(task.created_by),
                task_id=task.id,
                reader=reader,
                options=ImportOptions(
                    strategies=dict(options.get("strategies") or {}),
                    publish=bool(options.get("publish", False)),
                    confirmed_overwrites=dict(options.get("confirmed_overwrites") or {}),
                    settings=_open_settings(task.tenant_id, options.get("settings") or {}),
                ),
                log=log,
                progress=log.progress,
                on_backup=keep_backup,
            )
            log(MigrationLogLevel.INFO, f"开始导入，共 {len(reader.manifest.resources)} 个资源", None)
            outcome = importer.run()
            counts = outcome.counts
            failed, total = counts["failed"], counts["total"]
            status = (
                MigrationTaskStatus.SUCCEEDED
                if failed == 0
                else (MigrationTaskStatus.FAILED if failed == total else MigrationTaskStatus.PARTIAL)
            )
            log(
                MigrationLogLevel.INFO if failed == 0 else MigrationLogLevel.WARNING,
                f"导入完成：新建 {counts['created']}，覆盖 {counts['overwritten']}，副本 {counts['copied']}，"
                f"跳过 {counts['skipped']}，失败 {failed}",
                None,
            )
            _finish(
                task_id,
                status,
                summary={"counts": counts, "results": [item.to_dict() for item in outcome.results]},
                error=None if status != MigrationTaskStatus.FAILED else "全部资源导入失败",
            )
        except (ImportAbortedError, PackageError) as exc:
            message = exc.message if isinstance(exc, PackageError) else str(exc)
            log(MigrationLogLevel.ERROR, f"导入未执行：{message}", None)
            _finish(task_id, MigrationTaskStatus.FAILED, error=message)
        except Exception as exc:
            logger.exception("resource migration: import task %s failed", task_id)
            log(MigrationLogLevel.ERROR, f"导入失败：{exc}", None)
            _finish(task_id, MigrationTaskStatus.FAILED, error=str(exc))

    @staticmethod
    def cancel_import(*, tenant_id: str, task_id: str) -> dict[str, Any]:
        with session_factory.create_session() as session:
            task = _require_task(session, tenant_id, task_id, for_update=True)
            if task.status != MigrationTaskStatus.ANALYZED:
                raise MigrationError("invalid_state", "只有待确认的导入可以取消", 409)
            task.status = MigrationTaskStatus.CANCELLED
            task.finished_at = naive_utc_now()
            session.commit()
            return serialize_task(task)

    @staticmethod
    def delete_task(*, tenant_id: str, task_id: str) -> None:
        with session_factory.create_session() as session:
            task = _require_task(session, tenant_id, task_id, for_update=True)
            if task.status not in FINISHED_STATUSES and task.status != MigrationTaskStatus.ANALYZED:
                raise MigrationError("invalid_state", "执行中的任务不能删除", 409)
            for key in (task.package_key, task.backup_key):
                if key:
                    try:
                        storage.delete(key)
                    except Exception:
                        logger.warning("resource migration: cannot delete %s", key, exc_info=True)
            session.query(MigrationTaskLog).filter(MigrationTaskLog.task_id == task.id).delete(
                synchronize_session=False
            )
            session.delete(task)
            session.commit()


# -- helpers --------------------------------------------------------------------------------------


def _seal_settings(
    tenant_id: str, planned: dict[str, dict[str, Any]], settings: dict[str, dict[str, Any]]
) -> dict[str, dict[str, Any]]:
    """Check what was typed in against what the plan asked for, and encrypt it for the task row.

    Encrypted with the workspace's key like upstream keeps MCP URLs and headers: the task row
    outlives the import, and a URL may carry a key.
    """
    sealed: dict[str, dict[str, Any]] = {}
    for key, values in settings.items():
        inputs = (planned.get(key) or {}).get("inputs") or {}
        if not inputs:
            continue
        entry: dict[str, Any] = {}
        server_url = str(values.get("server_url") or "").strip()
        if server_url and "server_url" in inputs:
            parsed = urlparse(server_url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc:
                name = (planned.get(key) or {}).get("name") or key
                raise MigrationError("invalid_setting", f"「{name}」的服务地址不是有效的 http(s) 地址", 400)
            entry["server_url"] = encrypter.encrypt_token(tenant_id, server_url)
        allowed_headers = set(inputs.get("headers") or [])
        headers = {
            str(name): encrypter.encrypt_token(tenant_id, value)
            for name, value in (values.get("headers") or {}).items()
            if isinstance(value, str) and value.strip() and (name in allowed_headers or not allowed_headers)
        }
        if headers:
            entry["headers"] = headers
        allowed_fields = set(inputs.get("credentials") or [])
        credentials = {
            str(name): encrypter.encrypt_token(tenant_id, value)
            for name, value in (values.get("credentials") or {}).items()
            if isinstance(value, str) and value.strip() and name in allowed_fields
        }
        if credentials:
            entry["credentials"] = credentials
        if entry:
            sealed[key] = entry
    return sealed


def _open_settings(tenant_id: str, sealed: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    opened: dict[str, dict[str, Any]] = {}
    for key, entry in sealed.items():
        values: dict[str, Any] = {}
        if entry.get("server_url"):
            values["server_url"] = encrypter.decrypt_token(tenant_id, entry["server_url"])
        if entry.get("headers"):
            values["headers"] = {
                name: encrypter.decrypt_token(tenant_id, value) for name, value in entry["headers"].items()
            }
        if entry.get("credentials"):
            values["credentials"] = {
                name: encrypter.decrypt_token(tenant_id, value) for name, value in entry["credentials"].items()
            }
        opened[key] = values
    return opened


def _require_task(session: Session, tenant_id: str, task_id: str, *, for_update: bool = False) -> MigrationTask:
    stmt = select(MigrationTask).where(MigrationTask.id == task_id, MigrationTask.tenant_id == tenant_id)
    if for_update:
        stmt = stmt.with_for_update()
    task = session.scalar(stmt)
    if task is None:
        raise MigrationError("task_not_found", "任务不存在", 404)
    return task


def _account_names(session: Session, account_ids: list[str | None]) -> dict[str, str]:
    ids = [account_id for account_id in set(account_ids) if account_id]
    if not ids:
        return {}
    return dict(session.execute(select(Account.id, Account.name).where(Account.id.in_(ids))).tuples().all())


def _expire_if_stale(session: Session, task: MigrationTask) -> None:
    if task.status != MigrationTaskStatus.RUNNING or task.updated_at is None:
        return
    if naive_utc_now() - task.updated_at < STALE_AFTER:
        return
    task.status = MigrationTaskStatus.FAILED
    task.error = "执行进程中断，任务未能完成"
    task.finished_at = naive_utc_now()
    session.commit()


def _claim(task_id: str) -> MigrationTask | None:
    """Move a pending task to running. ``None`` when somebody else already did, or it is gone."""
    with session_factory.create_session() as session:
        task = session.scalar(select(MigrationTask).where(MigrationTask.id == task_id).with_for_update())
        if task is None or task.status != MigrationTaskStatus.PENDING:
            return None
        task.status = MigrationTaskStatus.RUNNING
        task.started_at = naive_utc_now()
        task.progress = 1
        session.commit()
        return task


def _finish(task_id: str, status: MigrationTaskStatus, **values: Any) -> None:
    with session_factory.create_session() as session:
        task = session.get(MigrationTask, task_id)
        if task is None:
            return
        for name, value in values.items():
            setattr(task, name, value)
        task.status = status
        task.progress = 100
        task.finished_at = naive_utc_now()
        session.commit()


def _dispatch(task_id: str, kind: MigrationTaskKind) -> None:
    from .tasks import MIGRATION_QUEUE, run_migration_task

    run_migration_task.apply_async(kwargs={"task_id": task_id, "kind": kind.value}, queue=MIGRATION_QUEUE)
