"""Installing a skill from SkillHub, checking installed skills for updates, and updating them.

**Install** resolves the version, downloads it and checks its fingerprint, gives it a local name
(``archive.local_name``), then makes an ordinary workspace skill of it through upstream's own
service: create, replace the draft with the package (``staffos.skill_drafts``), publish. The
installer creates it, so the installer owns it, like any skill they created by hand. A failure
after the skill was created removes it again -- it is new, and nothing refers to it yet.

**Update** does the same into the existing skill, keeping its name and display name. It is
always a person's decision, never a background job: an Agent binds a skill rather than a version
of it (``agent_skill_binding_snapshots`` records only the skill), so publishing a new version
changes every Agent that uses the skill at once, published ones included. The console shows who
uses it before asking. A skill published here since it was installed counts as changed here, and
overwriting that takes ``confirm_overwrite``; its versions stay in the version list to go back to.

**Checking for updates** is one ``check-updates`` call for every installed skill in the
workspace. It answers for what the person can see in SkillHub: a skill they have no access to
there reads as unavailable, which is what it is for them.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from itertools import starmap
from typing import Any

from sqlalchemy import delete, select

# Before ``skill_management_service``, on purpose: loading that one first trips upstream's import
# cycle between it and ``services.agent``. Loading the package first is the order the app uses.
import services.agent  # noqa: F401
from configs import dify_config
from core.db.session_factory import session_factory
from libs.datetime_utils import naive_utc_now
from models.skill import Skill
from services.skill_management_service import (
    SkillCreatePayload,
    SkillManagementService,
    SkillManagementServiceError,
    SkillPublishPayload,
)
from staffos.portal_access.identity import GatewayCredentials, VerifiedIdentity
from staffos.portal_access.models import ResourceType
from staffos.portal_access.policy import SKILL_EDIT_KEY, SKILL_PUBLISH_KEY, keys_on
from staffos.skill_drafts import restore_skill_draft

from . import MARKET_TAG
from . import archive as archives
from .client import SkillHubClient, SkillHubError
from .models import SkillMarketInstall

logger = logging.getLogger(__name__)


class MarketError(Exception):
    def __init__(self, code: str, message: str, status: int, **details: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details

    def to_dict(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.details}


@dataclass(frozen=True)
class Caller:
    """Who is asking: the console account and workspace, and their portal identity and session."""

    tenant_id: str
    account_id: str
    identity: VerifiedIdentity
    credentials: GatewayCredentials


def _text(value: object) -> str:
    return value.strip() if isinstance(value, str) else ""


def _version_of(value: object) -> str | None:
    if not isinstance(value, Mapping):
        return None
    return _text(value.get("version")) or None


def _summary(item: Mapping[str, Any]) -> dict[str, Any]:
    """The fields of a SkillHub skill the market page shows, under this API's own names."""
    return {
        "namespace": _text(item.get("namespace")),
        "slug": _text(item.get("slug")),
        "display_name": _text(item.get("displayNameZh")) or _text(item.get("displayName")) or _text(item.get("slug")),
        "summary": _text(item.get("summaryZh")) or _text(item.get("summary")),
        "download_count": item.get("downloadCount") or 0,
        "star_count": item.get("starCount") or 0,
        "rating_avg": float(item.get("ratingAvg") or 0),
        "latest_version": _version_of(item.get("publishedVersion")),
        "updated_at": item.get("updatedAt"),
    }


def _wrap(exc: SkillManagementServiceError) -> MarketError:
    return MarketError(exc.code, exc.message, exc.status_code)


class SkillMarketService:
    def __init__(self, client: SkillHubClient | None = None, skills: SkillManagementService | None = None) -> None:
        self._client = client or SkillHubClient()
        self._skills = skills or SkillManagementService()

    # -- what is installed ------------------------------------------------------------------

    @staticmethod
    def _live_installs(tenant_id: str) -> list[tuple[SkillMarketInstall, Skill]]:
        """Install rows whose skill still exists; a row without one is treated as absent."""
        with session_factory.create_session() as session:
            rows = session.execute(
                select(SkillMarketInstall, Skill)
                .join(
                    Skill, (Skill.id == SkillMarketInstall.skill_id) & (Skill.tenant_id == SkillMarketInstall.tenant_id)
                )
                .where(SkillMarketInstall.tenant_id == tenant_id)
            ).all()
            return [(install, skill) for install, skill in rows]

    @staticmethod
    def _install_dict(install: SkillMarketInstall, skill: Skill) -> dict[str, Any]:
        return {
            "skill_id": skill.id,
            "namespace": install.registry_namespace,
            "slug": install.registry_slug,
            "installed_version": install.installed_version,
            "installed_at": install.installed_at.isoformat(),
            # Published here since: the latest published version is no longer the one installed.
            "locally_modified": skill.latest_published_version_id != install.local_version_id,
        }

    def installs(self, caller: Caller) -> list[dict[str, Any]]:
        return list(starmap(self._install_dict, self._live_installs(caller.tenant_id)))

    # -- browsing ---------------------------------------------------------------------------

    def search(self, caller: Caller, *, q: str, namespace: str | None, page: int, size: int) -> dict[str, Any]:
        data = self._call(
            lambda: self._client.search(caller.credentials, q=q, namespace=namespace, page=page, size=size)
        )
        installed = {
            (install.registry_namespace, install.registry_slug): self._install_dict(install, skill)
            for install, skill in self._live_installs(caller.tenant_id)
        }
        items = []
        for raw in data.get("items") or []:
            if not isinstance(raw, Mapping):
                continue
            item = _summary(raw)
            items.append({**item, "install": installed.get((item["namespace"], item["slug"]))})
        return {"items": items, "total": data.get("total") or 0, "page": page, "size": size}

    def detail(self, caller: Caller, namespace: str, slug: str) -> dict[str, Any]:
        raw = self._call(lambda: self._client.detail(caller.credentials, namespace, slug))
        versions = self._call(lambda: self._client.versions(caller.credentials, namespace, slug))
        item = _summary(raw)
        readme = None
        if item["latest_version"]:
            try:
                readme = self._client.file_text(
                    caller.credentials, namespace, slug, item["latest_version"], archives.SKILL_MD
                )
            except SkillHubError:
                # The page still works without the preview; the install path reads the package itself.
                readme = None
        install = next(
            (
                self._install_dict(row, skill)
                for row, skill in self._live_installs(caller.tenant_id)
                if (row.registry_namespace, row.registry_slug) == (item["namespace"], item["slug"])
            ),
            None,
        )
        return {
            **item,
            "versions": [
                {
                    "version": _text(version.get("version")),
                    "status": _text(version.get("status")),
                    "changelog": _text(version.get("changelog")),
                    "published_at": version.get("publishedAt"),
                    "download_available": bool(version.get("downloadAvailable")),
                }
                for version in versions
            ],
            "readme": readme,
            "install": install,
        }

    # -- install ----------------------------------------------------------------------------

    def install(self, caller: Caller, *, namespace: str, slug: str, version: str | None) -> dict[str, Any]:
        resolved = self._call(lambda: self._client.resolve(caller.credentials, namespace, slug, version))
        namespace = _text(resolved.get("namespace")) or namespace
        slug = _text(resolved.get("slug")) or slug
        resolved_version = _text(resolved.get("version"))
        self._clear_stale_install(caller, namespace, slug)

        detail = self._call(lambda: self._client.detail(caller.credentials, namespace, slug))
        package = self._fetch(caller, namespace, slug, resolved)
        frontmatter = self._archive_step(lambda: archives.read_frontmatter(package))
        with session_factory.create_session() as session:
            taken = set(session.scalars(select(Skill.name).where(Skill.tenant_id == caller.tenant_id)))
        name = self._archive_step(lambda: archives.local_name(namespace, slug, taken))
        description = self._archive_step(
            lambda: archives.usable_description(
                frontmatter.get("description"), detail.get("summaryZh"), detail.get("summary")
            )
        )
        display_name = (_summary(detail)["display_name"] or name)[:128]
        package = self._archive_step(lambda: archives.rewrite_identity(package, name=name, description=description))

        try:
            created = self._skills.create_skill(
                tenant_id=caller.tenant_id,
                user_id=caller.account_id,
                payload=SkillCreatePayload(
                    name=name, display_name=display_name, description=description, tags=[MARKET_TAG]
                ),
            )
        except SkillManagementServiceError as exc:
            raise _wrap(exc) from exc
        skill_id = str(created["id"])
        try:
            published = self._publish_package(
                caller,
                skill_id=skill_id,
                package=package,
                display_name=display_name,
                description=description,
                note=f"技能市场 @{namespace}/{slug}@{resolved_version}",
                version=resolved_version,
            )
            with session_factory.create_session() as session:
                session.add(
                    SkillMarketInstall(
                        tenant_id=caller.tenant_id,
                        skill_id=skill_id,
                        registry_namespace=namespace,
                        registry_slug=slug,
                        installed_version=resolved_version,
                        fingerprint=_text(resolved.get("fingerprint")),
                        local_version_id=published,
                        installed_by=caller.account_id,
                        installed_at=naive_utc_now(),
                    )
                )
                session.commit()
        except Exception:
            self._discard(caller.tenant_id, skill_id)
            raise
        return {"skill_id": skill_id, "name": name, "display_name": display_name, "installed_version": resolved_version}

    def _clear_stale_install(self, caller: Caller, namespace: str, slug: str) -> None:
        """Refuse a coordinate already installed here; forget one whose skill was deleted."""
        with session_factory.create_session() as session:
            install = session.scalar(
                select(SkillMarketInstall).where(
                    SkillMarketInstall.tenant_id == caller.tenant_id,
                    SkillMarketInstall.registry_namespace == namespace,
                    SkillMarketInstall.registry_slug == slug,
                )
            )
            if install is None:
                return
            alive = session.scalar(
                select(Skill.id).where(Skill.id == install.skill_id, Skill.tenant_id == caller.tenant_id)
            )
            if alive is not None:
                raise MarketError(
                    "already_installed", "This skill is already installed in the workspace.", 409, skill_id=alive
                )
            session.execute(delete(SkillMarketInstall).where(SkillMarketInstall.id == install.id))
            session.commit()

    def _discard(self, tenant_id: str, skill_id: str) -> None:
        try:
            self._skills.delete_skill(tenant_id=tenant_id, skill_id=skill_id)
        except Exception:
            logger.exception("skill market: could not remove the half-installed skill %s", skill_id)

    # -- updates ----------------------------------------------------------------------------

    def check_updates(self, caller: Caller) -> list[dict[str, Any]]:
        installed = self._live_installs(caller.tenant_id)
        if not installed:
            return []
        refs = [
            {
                "namespace": install.registry_namespace,
                "slug": install.registry_slug,
                "version": install.installed_version,
                "fingerprint": install.fingerprint,
            }
            for install, _skill in installed
        ]
        results = self._call(lambda: self._client.check_updates(caller.credentials, refs))
        by_coordinate = {(_text(item.get("namespace")), _text(item.get("slug"))): item for item in results}
        checks = []
        for install, skill in installed:
            result = by_coordinate.get((install.registry_namespace, install.registry_slug)) or {"unavailable": True}
            checks.append(
                {
                    **self._install_dict(install, skill),
                    "latest_version": _text(result.get("latestVersion")) or None,
                    "has_update": bool(result.get("hasUpdate")),
                    "rereleased": bool(result.get("rereleased")),
                    "installed_yanked": bool(result.get("installedYanked")),
                    "unavailable": bool(result.get("unavailable")),
                    "changelog": _text(result.get("changelog")) or None,
                }
            )
        return checks

    def update(self, caller: Caller, skill_id: str, *, version: str | None, confirm_overwrite: bool) -> dict[str, Any]:
        install, skill = next(
            ((row, found) for row, found in self._live_installs(caller.tenant_id) if found.id == skill_id),
            (None, None),
        )
        if install is None or skill is None:
            raise MarketError("not_installed", "This skill was not installed from the skill market.", 404)
        self._require_keys(caller, skill_id, {SKILL_EDIT_KEY, SKILL_PUBLISH_KEY})
        if skill.latest_published_version_id != install.local_version_id and not confirm_overwrite:
            raise MarketError(
                "local_changes",
                "This skill was published here since it was installed; updating overwrites those changes.",
                409,
            )

        namespace, slug = install.registry_namespace, install.registry_slug
        resolved = self._call(lambda: self._client.resolve(caller.credentials, namespace, slug, version))
        resolved_version = _text(resolved.get("version"))
        package = self._fetch(caller, namespace, slug, resolved)
        frontmatter = self._archive_step(lambda: archives.read_frontmatter(package))
        description = self._archive_step(
            lambda: archives.usable_description(frontmatter.get("description"), skill.description)
        )
        package = self._archive_step(
            lambda: archives.rewrite_identity(package, name=skill.name, description=description)
        )
        published = self._publish_package(
            caller,
            skill_id=skill_id,
            package=package,
            display_name=skill.display_name,
            description=description,
            note=f"技能市场更新 @{namespace}/{slug}@{resolved_version}",
            version=resolved_version,
        )
        with session_factory.create_session() as session:
            row = session.get(SkillMarketInstall, install.id)
            if row is not None:
                row.installed_version = resolved_version
                row.fingerprint = _text(resolved.get("fingerprint"))
                row.local_version_id = published
                session.commit()
        return {"skill_id": skill_id, "installed_version": resolved_version}

    def _require_keys(self, caller: Caller, skill_id: str, needed: set[str]) -> None:
        with session_factory.create_session() as session:
            held = keys_on(session, caller.tenant_id, caller.account_id, caller.identity, ResourceType.SKILL, skill_id)
        if not needed <= held:
            raise MarketError("forbidden", "You may not change this skill.", 403)

    # -- shared steps -----------------------------------------------------------------------

    def _fetch(self, caller: Caller, namespace: str, slug: str, resolved: Mapping[str, Any]) -> bytes:
        version = _text(resolved.get("version"))
        max_bytes = dify_config.UPLOAD_SKILL_FILE_SIZE_LIMIT * 1024 * 1024
        package = self._call(
            lambda: self._client.download(caller.credentials, namespace, slug, version, max_bytes=max_bytes)
        )
        expected = _text(resolved.get("fingerprint"))
        actual = self._archive_step(lambda: archives.fingerprint(package))
        if actual != expected:
            logger.warning(
                "skill market: @%s/%s@%s fingerprint %s, resolve said %s", namespace, slug, version, actual, expected
            )
            raise MarketError(
                "fingerprint_mismatch",
                "The downloaded package does not match the version the skill market resolved. Try again.",
                502,
            )
        return package

    def _publish_package(
        self,
        caller: Caller,
        *,
        skill_id: str,
        package: bytes,
        display_name: str,
        description: str,
        note: str,
        version: str,
    ) -> str:
        """Replace the draft with the package and publish it. Returns the new local version id."""
        try:
            restore_skill_draft(
                self._skills,
                tenant_id=caller.tenant_id,
                account_id=caller.account_id,
                skill_id=skill_id,
                archive=package,
                display_name=display_name,
                description=description,
            )
            version_row = self._skills.publish_skill(
                tenant_id=caller.tenant_id,
                user_id=caller.account_id,
                skill_id=skill_id,
                payload=SkillPublishPayload(publish_note=note[:1024], version_name=version[:128]),
            )
        except SkillManagementServiceError as exc:
            raise _wrap(exc) from exc
        return str(version_row["id"])

    @staticmethod
    def _call[T](call: Callable[[], T]) -> T:
        try:
            return call()
        except SkillHubError as exc:
            raise MarketError(exc.code, exc.message, exc.status) from exc

    @staticmethod
    def _archive_step[T](step: Callable[[], T]) -> T:
        try:
            return step()
        except archives.ArchiveError as exc:
            raise MarketError(exc.code, exc.message, 422) from exc
