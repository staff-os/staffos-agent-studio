"""Console endpoints for resource migration, under ``/console/api/staffos/migration``.

Workspace admins and owners only, all of them, reads included. An export can carry every secret
in the workspace and an import can overwrite any resource in it, so the boundary is drawn around
the surface rather than around individual actions -- and the resource tree is itself a full
inventory of the workspace, which is not a member's to browse past the data permissions that
normally narrow what they see.

Thin like the other enterprise controllers: parse, call ``staffos.migration.service``, dump.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

from flask import Response, request
from flask_restx import Resource
from pydantic import BaseModel, Field
from werkzeug.exceptions import Forbidden

from controllers.common.schema import register_schema_models
from controllers.console.wraps import (
    account_initialization_required,
    model_validate,
    setup_required,
    with_current_tenant_id,
    with_current_user,
)
from controllers.staffos.console_api import console_ns
from libs.login import login_required
from models.account import Account
from staffos.migration.package import MAX_PACKAGE_BYTES, ExportVersion
from staffos.migration.service import MigrationError, MigrationService


class ResolvePayload(BaseModel):
    keys: list[str] = Field(default_factory=list, max_length=500)
    version: ExportVersion = ExportVersion.PUBLISHED
    #: Carry knowledge bases (settings and original files) instead of matching them by name.
    include_datasets: bool = False


class ExportPayload(ResolvePayload):
    include_secrets: bool = False


class ResourceSettingsPayload(BaseModel):
    """What may be typed in for one resource at import; see ``planner._inputs``."""

    server_url: str | None = Field(default=None, max_length=2048)
    headers: dict[str, str] = Field(default_factory=dict, max_length=50)
    #: Secret fields of a model credential the package lacks, by the provider form's names.
    credentials: dict[str, str] = Field(default_factory=dict, max_length=50)


class ConfirmImportPayload(BaseModel):
    strategies: dict[str, str] = Field(default_factory=dict)
    #: Off by default: imported resources stay drafts until published, here or by hand later.
    publish: bool = False
    #: Required when any resource would be updated in place; see ``MigrationService.confirm_import``.
    confirm_overwrite: bool = False
    #: Resource key -> settings for this environment, e.g. an MCP server's URL. Stored encrypted.
    settings: dict[str, ResourceSettingsPayload] = Field(default_factory=dict, max_length=500)


register_schema_models(console_ns, ResolvePayload, ExportPayload, ResourceSettingsPayload, ConfirmImportPayload)


def _require_admin(account: Account) -> None:
    if not account.is_admin_or_owner:
        raise Forbidden("resource migration requires workspace admin or owner")


def _error(exc: MigrationError) -> tuple[dict[str, Any], int]:
    return {"code": exc.code, "message": exc.message}, exc.status


def _int_arg(name: str, default: int, *, low: int, high: int) -> int:
    try:
        return max(low, min(int(request.args.get(name, default)), high))
    except (TypeError, ValueError):
        return default


@console_ns.route("/migration/resources")
class StaffOSMigrationResources(Resource):
    @console_ns.doc("staffos_migration_resources")
    @console_ns.doc(description="Every app, agent and skill in the workspace, grouped for the export tree.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str):
        _require_admin(current_user)
        try:
            version = ExportVersion(request.args.get("version") or ExportVersion.PUBLISHED.value)
        except ValueError:
            version = ExportVersion.PUBLISHED
        return MigrationService.resource_tree(tenant_id=current_tenant_id, version=version), 200


@console_ns.route("/migration/resolve")
class StaffOSMigrationResolve(Resource):
    @console_ns.doc("staffos_migration_resolve")
    @console_ns.doc(description="The full set of resources an export of the selection would contain.")
    @console_ns.expect(console_ns.models[ResolvePayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    @model_validate(ResolvePayload)
    def post(self, args: ResolvePayload, current_user: Account, current_tenant_id: str):
        _require_admin(current_user)
        try:
            return MigrationService.resolve(
                tenant_id=current_tenant_id,
                keys=args.keys,
                version=args.version,
                include_datasets=args.include_datasets,
            ), 200
        except MigrationError as exc:
            return _error(exc)


@console_ns.route("/migration/exports")
class StaffOSMigrationExports(Resource):
    @console_ns.doc("staffos_migration_create_export")
    @console_ns.doc(description="Queue an export of the selection and everything it depends on.")
    @console_ns.expect(console_ns.models[ExportPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    @model_validate(ExportPayload)
    def post(self, args: ExportPayload, current_user: Account, current_tenant_id: str):
        _require_admin(current_user)
        try:
            return MigrationService.create_export(
                tenant_id=current_tenant_id,
                account=current_user,
                keys=args.keys,
                version=args.version,
                include_secrets=args.include_secrets,
                include_datasets=args.include_datasets,
            ), 201
        except MigrationError as exc:
            return _error(exc)


@console_ns.route("/migration/imports")
class StaffOSMigrationImports(Resource):
    @console_ns.doc("staffos_migration_upload_import")
    @console_ns.doc(description="Upload a package and compare it with this workspace. Writes nothing yet.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def post(self, current_user: Account, current_tenant_id: str):
        _require_admin(current_user)
        upload = request.files.get("file")
        if upload is None or not upload.filename:
            return {"code": "no_file", "message": "请上传迁移包"}, 400
        content = upload.stream.read(MAX_PACKAGE_BYTES + 1)
        if len(content) > MAX_PACKAGE_BYTES:
            return {"code": "package_too_large", "message": "迁移包超过 512 MB 上限"}, 413
        try:
            return MigrationService.analyze_upload(
                tenant_id=current_tenant_id, account=current_user, filename=upload.filename, content=content
            ), 201
        except MigrationError as exc:
            return _error(exc)


@console_ns.route("/migration/imports/<uuid:task_id>/confirm")
class StaffOSMigrationImportConfirm(Resource):
    @console_ns.doc("staffos_migration_confirm_import")
    @console_ns.doc(description="Run an analysed import with a strategy per resource.")
    @console_ns.expect(console_ns.models[ConfirmImportPayload.__name__])
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    @model_validate(ConfirmImportPayload)
    def post(self, args: ConfirmImportPayload, current_user: Account, current_tenant_id: str, task_id):
        _require_admin(current_user)
        try:
            return MigrationService.confirm_import(
                tenant_id=current_tenant_id,
                task_id=str(task_id),
                strategies=args.strategies,
                publish=args.publish,
                confirm_overwrite=args.confirm_overwrite,
                settings={key: value.model_dump(exclude_none=True) for key, value in args.settings.items()},
            ), 200
        except MigrationError as exc:
            return _error(exc)


@console_ns.route("/migration/imports/<uuid:task_id>/cancel")
class StaffOSMigrationImportCancel(Resource):
    @console_ns.doc("staffos_migration_cancel_import")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def post(self, current_user: Account, current_tenant_id: str, task_id):
        _require_admin(current_user)
        try:
            return MigrationService.cancel_import(tenant_id=current_tenant_id, task_id=str(task_id)), 200
        except MigrationError as exc:
            return _error(exc)


@console_ns.route("/migration/tasks")
class StaffOSMigrationTasks(Resource):
    @console_ns.doc("staffos_migration_list_tasks")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str):
        _require_admin(current_user)
        return MigrationService.list_tasks(
            tenant_id=current_tenant_id,
            page=_int_arg("page", 1, low=1, high=10_000),
            limit=_int_arg("limit", 20, low=1, high=100),
            kind=request.args.get("kind"),
        ), 200


@console_ns.route("/migration/tasks/<uuid:task_id>")
class StaffOSMigrationTask(Resource):
    @console_ns.doc("staffos_migration_get_task")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, task_id):
        _require_admin(current_user)
        try:
            return MigrationService.get_task(tenant_id=current_tenant_id, task_id=str(task_id)), 200
        except MigrationError as exc:
            return _error(exc)

    @console_ns.doc("staffos_migration_delete_task")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def delete(self, current_user: Account, current_tenant_id: str, task_id):
        _require_admin(current_user)
        try:
            MigrationService.delete_task(tenant_id=current_tenant_id, task_id=str(task_id))
            return {"result": "success"}, 200
        except MigrationError as exc:
            return _error(exc)


@console_ns.route("/migration/tasks/<uuid:task_id>/logs")
class StaffOSMigrationTaskLogs(Resource):
    @console_ns.doc("staffos_migration_task_logs")
    @console_ns.doc(description="Log lines after ?after=<seq>, oldest first.")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, task_id):
        _require_admin(current_user)
        try:
            return MigrationService.list_logs(
                tenant_id=current_tenant_id,
                task_id=str(task_id),
                after=_int_arg("after", 0, low=0, high=10_000_000),
                limit=_int_arg("limit", 200, low=1, high=1000),
            ), 200
        except MigrationError as exc:
            return _error(exc)


@console_ns.route("/migration/tasks/<uuid:task_id>/download")
class StaffOSMigrationTaskDownload(Resource):
    @console_ns.doc("staffos_migration_download")
    @console_ns.doc(description="The task's package (?file=package) or pre-import backup (?file=backup).")
    @setup_required
    @login_required
    @account_initialization_required
    @with_current_tenant_id
    @with_current_user
    def get(self, current_user: Account, current_tenant_id: str, task_id):
        _require_admin(current_user)
        which = "backup" if request.args.get("file") == "backup" else "package"
        try:
            name, payload = MigrationService.open_file(tenant_id=current_tenant_id, task_id=str(task_id), which=which)
        except MigrationError as exc:
            return _error(exc)
        return Response(
            payload,
            mimetype="application/zip",
            headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}"},
        )
