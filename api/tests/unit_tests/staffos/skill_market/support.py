"""Skill packages as SkillHub serves them, and a SkillHub that serves them from memory."""

from __future__ import annotations

import hashlib
import io
import zipfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from staffos.portal_access.identity import GatewayCredentials
from staffos.skill_market.client import SkillHubError

Files = Mapping[str, str | bytes]


def package(files: Files) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files.items():
            archive.writestr(path, content)
    return output.getvalue()


def skill_md(name: str, description: str | None = "Reviews code.", body: str = "# Steps\n\nRead the diff.\n") -> str:
    lines = [f"name: {name}"]
    if description is not None:
        lines.append(f"description: {description}")
    return "---\n" + "\n".join(lines) + "\n---\n" + body


def skillhub_fingerprint(files: Files) -> str:
    """SkillHub's ``computeFingerprint``, written out independently of the code under test."""
    lines = []
    for path in sorted(files):
        content = files[path]
        data = content.encode() if isinstance(content, str) else content
        lines.append(f"{path}:{hashlib.sha256(data).hexdigest()}\n")
    return "sha256:" + hashlib.sha256("".join(lines).encode()).hexdigest()


@dataclass
class _Skill:
    detail: dict[str, object]
    versions: dict[str, Files]


@dataclass
class FakeSkillHub:
    """One SkillHub skill per coordinate, each with versions of files. Records what was asked."""

    skills: dict[tuple[str, str], _Skill] = field(default_factory=dict)
    calls: list[tuple[str, tuple[object, ...]]] = field(default_factory=list)
    corrupt_downloads: bool = False
    update_results: list[Mapping[str, object]] | None = None

    def add(
        self,
        namespace: str,
        slug: str,
        versions: Mapping[str, Files],
        *,
        display_name: str = "代码评审",
        summary: str = "Reviews code.",
    ) -> None:
        detail: dict[str, object] = {
            "namespace": namespace,
            "slug": slug,
            "displayName": display_name,
            "summary": summary,
            "downloadCount": 3,
            "publishedVersion": {"version": list(versions)[-1]},
        }
        self.skills[(namespace, slug)] = _Skill(detail, dict(versions))

    def _skill(self, namespace: str, slug: str) -> _Skill:
        try:
            return self.skills[(namespace, slug)]
        except KeyError:
            raise SkillHubError("skill_market_not_found", "Not found in the skill market.", 404) from None

    def search(self, _credentials: GatewayCredentials, *, q: str, namespace: str | None, page: int, size: int):
        self.calls.append(("search", (q, namespace)))
        items = [skill.detail for skill in self.skills.values()]
        return {"items": items, "total": len(items), "page": page, "size": size}

    def detail(self, _credentials: GatewayCredentials, namespace: str, slug: str):
        return self._skill(namespace, slug).detail

    def versions(self, _credentials: GatewayCredentials, namespace: str, slug: str):
        return [
            {"version": version, "status": "PUBLISHED", "downloadAvailable": True}
            for version in reversed(self._skill(namespace, slug).versions)
        ]

    def file_text(self, _credentials: GatewayCredentials, namespace: str, slug: str, version: str, path: str) -> str:
        content = self._skill(namespace, slug).versions[version][path]
        return content if isinstance(content, str) else content.decode()

    def resolve(self, _credentials: GatewayCredentials, namespace: str, slug: str, version: str | None):
        self.calls.append(("resolve", (namespace, slug, version)))
        versions = self._skill(namespace, slug).versions
        chosen = version or list(versions)[-1]
        if chosen not in versions:
            raise SkillHubError("skill_market_not_found", "No such version.", 404)
        return {
            "namespace": namespace,
            "slug": slug,
            "version": chosen,
            "fingerprint": skillhub_fingerprint(versions[chosen]),
        }

    def check_updates(self, _credentials: GatewayCredentials, installed: Sequence[Mapping[str, str]]):
        self.calls.append(("check_updates", tuple(dict(ref) for ref in installed)))
        if self.update_results is not None:
            return self.update_results
        results = []
        for ref in installed:
            latest = list(self.skills[(ref["namespace"], ref["slug"])].versions)[-1]
            results.append(
                {
                    "namespace": ref["namespace"],
                    "slug": ref["slug"],
                    "installedVersion": ref["version"],
                    "latestVersion": latest,
                    "hasUpdate": latest != ref["version"],
                }
            )
        return results

    def download(
        self, _credentials: GatewayCredentials, namespace: str, slug: str, version: str, *, max_bytes: int
    ) -> bytes:
        self.calls.append(("download", (namespace, slug, version)))
        files = dict(self._skill(namespace, slug).versions[version])
        if self.corrupt_downloads:
            files["extra.txt"] = "not what resolve promised"
        data = package(files)
        if len(data) > max_bytes:
            raise SkillHubError("archive_too_large", "The skill package exceeds the upload size limit.", 413)
        return data
