"""The migration package: one zip, one manifest, one entry per resource.

Layout::

    manifest.json                       what is in here, where it came from, what depends on what
    resources/app/<id>/app.yml          app DSL, exactly as upstream exports it
    resources/agent/<id>/app.yml        the agent's backing Agent App DSL
    resources/skill/<id>/skill.zip      the skill's files, as a skill archive
    resources/api_tool/<id>/provider.json
    resources/mcp/<id>/provider.json    an MCP server: identifier, settings, cached tool list, and --
                                        only with secrets -- its URL, headers and OAuth client
    resources/tool_credential/<id>/credential.json
                                        a builtin / plugin tool credential's values (secrets only)
    resources/model_credential/<id>/credential.json
                                        a model provider's or custom model's credential: its plain
                                        fields always, its secret fields only with secrets
    resources/dataset/<id>/dataset.json a knowledge base's settings and its documents, each pointing
                                        at its original uploaded file under ``files/``
    files/<sha256>                      files an agent carries in its own config (config_skills,
                                        config_files), and app API keys when secrets are included,
                                        deduplicated by content

Workflow tools have no file: everything they are is in their manifest entry. Neither does a tool
credential exported without secrets: its entry still says which provider must be authorised, and
lets the import point references at a credential the target already has.

The payload of every app and agent is the upstream DSL rather than a format of our own, on purpose.
The DSL is what upstream versions, migrates (``check_version_compatibility``) and keeps importable
across releases; anything this layer invented would be one more format to keep in step with
upstream's schema changes. The manifest only adds what the DSL cannot say: which resources depend
on which, which ones were published, and which ids they had at the source -- the last being what
lets an import recognise a resource it has seen before.

Reading is defensive because a package is an upload. Only paths the manifest names are read, every
one of them must sit under ``resources/`` or ``files/``, and the uncompressed total is capped
before anything is inflated.
"""

from __future__ import annotations

import hashlib
import io
import json
import posixpath
import zipfile
from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from configs import dify_config

PACKAGE_FORMAT: Literal["staffos-resource-migration"] = "staffos-resource-migration"
#: 版本 2 支持 MCP 和工具凭据，3 支持模型凭据，4 支持知识库，5 支持应用和智能体的 API Key 附件。
#: 旧版本导入器会提示升级，避免导入新版包时遗漏凭据。
PACKAGE_FORMAT_VERSION = 5
MANIFEST_PATH = "manifest.json"

#: Largest package accepted for upload, and largest total it may inflate to. Skills alone may be
#: 200 MB each (``_MAX_SKILL_BYTES`` upstream), so the inflated cap is the one that matters.
MAX_PACKAGE_BYTES = 512 * 1024 * 1024
MAX_UNCOMPRESSED_BYTES = 2 * 1024 * 1024 * 1024
MAX_ENTRIES = 10_000


class ResourceType(StrEnum):
    APP = "app"
    AGENT = "agent"
    SKILL = "skill"
    WORKFLOW_TOOL = "workflow_tool"
    API_TOOL = "api_tool"
    MCP = "mcp"
    TOOL_CREDENTIAL = "tool_credential"
    MODEL_CREDENTIAL = "model_credential"
    DATASET = "dataset"


#: What can be picked in the tree. The others only ever arrive as somebody's dependency.
SELECTABLE_TYPES = (ResourceType.APP, ResourceType.AGENT, ResourceType.SKILL)


class ExportVersion(StrEnum):
    """Which state of each resource goes into the package.

    ``PUBLISHED`` takes what is live -- the published workflow, the active agent snapshot, the
    latest skill version -- and falls back to the draft for a resource never published. An import
    of such a package publishes what it imports, so the target ends up serving what the source
    served. ``DRAFT`` takes the editable state and leaves publishing to whoever opens it next.
    """

    PUBLISHED = "published"
    DRAFT = "draft"


def resource_key(resource_type: ResourceType | str, resource_id: str) -> str:
    return f"{ResourceType(resource_type).value}:{resource_id}"


def split_key(key: str) -> tuple[ResourceType, str]:
    resource_type, _, resource_id = key.partition(":")
    if not resource_id:
        raise ValueError(f"invalid resource key {key!r}")
    return ResourceType(resource_type), resource_id


class PackageError(Exception):
    """A package that cannot be read. ``code`` is stable; ``message`` is for people."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class PackageSource(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tenant_id: str
    tenant_name: str = ""
    exported_by: str = ""
    exported_at: datetime
    console_url: str = ""
    app_version: str = ""


class PackageOptions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    version: ExportVersion = ExportVersion.PUBLISHED
    include_secrets: bool = False
    #: Knowledge bases travel as resources (settings and original files, re-indexed on import)
    #: rather than as references matched by name.
    include_datasets: bool = False


class ResourceOrigin(BaseModel):
    """Where a resource was first created: the identity it keeps however many hops it makes.

    Ids are not stable across environments -- skills, agents and custom tools get a fresh id when
    imported, and any resource does when its id is already taken -- so ``(tenant_id, id)`` of the
    first environment is what tells "the same object, again" apart from "another one that happens
    to share a name". An import records it next to the lineage row; an export from that
    environment hands it on unchanged, so A -> B -> C and A -> B -> A both still recognise it.
    """

    model_config = ConfigDict(extra="ignore")

    tenant_id: str
    id: str


class PackageResource(BaseModel):
    model_config = ConfigDict(extra="ignore")

    key: str
    type: ResourceType
    id: str
    name: str
    #: Absent in packages from before origins were recorded; read as the exporting workspace's own.
    origin: ResourceOrigin | None = None
    #: Picked by whoever exported, as opposed to pulled in because something picked depends on it.
    selected: bool = False
    #: Whether the source served a published version of it. See ``ExportVersion``.
    published: bool = False
    path: str | None = None
    sha256: str | None = None
    #: 应用 API Key 附件在 files 里的 SHA-256。旧包和未导出 Key 的资源为空。
    app_api_keys_file: str | None = None
    depends_on: list[str] = Field(default_factory=list)
    #: Type-specific details the importer needs and the DSL does not carry.
    meta: dict[str, Any] = Field(default_factory=dict)


class ExternalRef(BaseModel):
    """Something a packaged resource uses that the package does not carry."""

    model_config = ConfigDict(extra="ignore")

    id: str
    name: str = ""
    referenced_by: list[str] = Field(default_factory=list)


class ExternalRefs(BaseModel):
    model_config = ConfigDict(extra="ignore")

    #: Knowledge bases. Not migrated -- their documents are not -- but matched by name on import.
    datasets: list[ExternalRef] = Field(default_factory=list)
    #: MCP servers the package does not carry. Since format version 2 every server that still
    #: exists travels as an ``mcp`` resource; this lists only those in older packages.
    mcp_providers: list[ExternalRef] = Field(default_factory=list)
    #: Plugin dependencies, as upstream's DSL lists them (``PluginDependency`` dumps).
    plugins: list[dict[str, Any]] = Field(default_factory=list)


class PackageFile(BaseModel):
    model_config = ConfigDict(extra="ignore")

    sha256: str
    name: str
    size: int
    mime_type: str | None = None
    path: str


class Manifest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    format: Literal["staffos-resource-migration"] = PACKAGE_FORMAT
    format_version: int = PACKAGE_FORMAT_VERSION
    source: PackageSource
    options: PackageOptions = Field(default_factory=PackageOptions)
    resources: list[PackageResource] = Field(default_factory=list)
    external_refs: ExternalRefs = Field(default_factory=ExternalRefs)
    files: list[PackageFile] = Field(default_factory=list)

    def resource(self, key: str) -> PackageResource | None:
        return next((item for item in self.resources if item.key == key), None)


def resource_path(resource_type: ResourceType, resource_id: str, filename: str) -> str:
    return f"resources/{resource_type.value}/{resource_id}/{filename}"


def sha256_hex(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


class PackageWriter:
    """Accumulates entries in memory and produces the zip.

    In memory because every payload is already bytes by the time it reaches here -- DSLs are
    rendered strings, skill archives come back from upstream as bytes -- and the package is
    bounded by ``MAX_PACKAGE_BYTES`` like any upload of it would be.
    """

    def __init__(self, manifest: Manifest) -> None:
        self.manifest = manifest
        self._entries: dict[str, bytes] = {}

    def add_resource(
        self, resource: PackageResource, filename: str | None = None, payload: bytes | None = None
    ) -> None:
        if filename is not None and payload is not None:
            path = resource_path(resource.type, resource.id, filename)
            self._entries[path] = payload
            resource.path = path
            resource.sha256 = sha256_hex(payload)
        self.manifest.resources.append(resource)

    def add_file(self, *, name: str, payload: bytes, mime_type: str | None) -> str:
        digest = sha256_hex(payload)
        if not any(item.sha256 == digest for item in self.manifest.files):
            path = f"files/{digest}"
            self._entries[path] = payload
            self.manifest.files.append(
                PackageFile(sha256=digest, name=name, size=len(payload), mime_type=mime_type, path=path)
            )
        return digest

    def has_file(self, digest: str) -> bool:
        return any(item.sha256 == digest for item in self.manifest.files)

    def build(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(MANIFEST_PATH, self.manifest.model_dump_json(indent=2))
            for path, payload in self._entries.items():
                archive.writestr(path, payload)
        return output.getvalue()


def _safe_member(path: str) -> bool:
    if not path or path.startswith("/") or "\\" in path:
        return False
    normalized = posixpath.normpath(path)
    if normalized != path or normalized.startswith(".."):
        return False
    return normalized.startswith(("resources/", "files/"))


class PackageReader:
    """Reads a package that has passed ``open``'s checks."""

    def __init__(self, archive: zipfile.ZipFile, manifest: Manifest) -> None:
        self._archive = archive
        self.manifest = manifest

    @classmethod
    def open(cls, payload: bytes) -> PackageReader:
        if len(payload) > MAX_PACKAGE_BYTES:
            raise PackageError("package_too_large", "迁移包超过 512 MB 上限")
        try:
            archive = zipfile.ZipFile(io.BytesIO(payload))
        except zipfile.BadZipFile as exc:
            raise PackageError("not_a_zip", "文件不是有效的 zip 压缩包") from exc

        infos = archive.infolist()
        if len(infos) > MAX_ENTRIES:
            raise PackageError("too_many_entries", "压缩包内文件数量过多")
        if sum(info.file_size for info in infos) > MAX_UNCOMPRESSED_BYTES:
            raise PackageError("package_too_large", "压缩包解压后超过 2 GB 上限")
        try:
            raw_manifest = archive.read(MANIFEST_PATH)
        except KeyError as exc:
            raise PackageError("missing_manifest", "压缩包里没有 manifest.json，不是资源迁移导出的包") from exc
        try:
            data = json.loads(raw_manifest)
        except ValueError as exc:
            raise PackageError("invalid_manifest", "manifest.json 不是合法的 JSON") from exc
        legacy_format = dify_config.STAFFOS_LEGACY_MIGRATION_PACKAGE_FORMAT or PACKAGE_FORMAT
        if not isinstance(data, dict) or data.get("format") not in (PACKAGE_FORMAT, legacy_format):
            raise PackageError("invalid_manifest", "manifest.json 不是资源迁移包的清单")
        data["format"] = PACKAGE_FORMAT
        if int(data.get("format_version") or 0) > PACKAGE_FORMAT_VERSION:
            raise PackageError(
                "unsupported_version",
                f"迁移包格式版本 {data.get('format_version')} 高于本环境支持的 "
                f"{PACKAGE_FORMAT_VERSION}，请先升级本环境",
            )
        try:
            manifest = Manifest.model_validate(data)
        except ValidationError as exc:
            raise PackageError("invalid_manifest", f"manifest.json 内容不完整：{exc.errors()[0]['msg']}") from exc

        names = set(archive.namelist())
        keys: set[str] = set()
        for resource in manifest.resources:
            if resource.key != resource_key(resource.type, resource.id) or resource.key in keys:
                raise PackageError("invalid_manifest", f"清单里的资源 {resource.key} 重复或标识不一致")
            keys.add(resource.key)
            if resource.path is not None and (not _safe_member(resource.path) or resource.path not in names):
                raise PackageError("missing_entry", f"资源 {resource.name} 的文件 {resource.path} 缺失或路径非法")
        for item in manifest.files:
            if not _safe_member(item.path) or item.path not in names:
                raise PackageError("missing_entry", f"附件 {item.name} 缺失或路径非法")
        return cls(archive, manifest)

    def read_resource(self, resource: PackageResource) -> bytes:
        if resource.path is None:
            raise PackageError("missing_entry", f"资源 {resource.name} 没有内容文件")
        payload = self._archive.read(resource.path)
        if resource.sha256 and sha256_hex(payload) != resource.sha256:
            raise PackageError("checksum_mismatch", f"资源 {resource.name} 的内容校验失败，迁移包可能已损坏")
        return payload

    def read_file(self, digest: str) -> bytes | None:
        item = next((entry for entry in self.manifest.files if entry.sha256 == digest), None)
        if item is None:
            return None
        payload = self._archive.read(item.path)
        if sha256_hex(payload) != item.sha256:
            raise PackageError("checksum_mismatch", f"附件 {item.name} 的内容校验失败，迁移包可能已损坏")
        return payload
