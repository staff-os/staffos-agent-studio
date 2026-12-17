"""What is done to a package downloaded from SkillHub before it becomes a workspace skill.

**The fingerprint is checked.** SkillHub's fingerprint is not a hash of the zip: it is SHA-256
over the package's files, one ``<path>:<sha256 of the content>`` line each, sorted by path
(``SkillQueryService.computeFingerprint``). Its bundles hold the files at exactly those paths, so
the same digest is recomputed from the zip and a package that does not match what ``resolve``
promised is refused.

**The skill gets a local name.** A workspace skill's name is unique in the workspace and must be
lowercase ASCII words joined by single hyphens (``validate_skill_name``); a SkillHub slug is unique
only within its namespace and may be Chinese. ``local_name`` picks the slug when it fits, then the
slug with its namespace, then a stable digest of the coordinate.

**SKILL.md is made to agree.** Upstream reads the skill's name and description from SKILL.md and
refuses a package whose name is not a valid skill name -- and SkillHub accepts names it only
slugifies, such as ``Code Review``. So the frontmatter ``name`` is set to the local name, and a
missing or overlong ``description`` to one upstream accepts, before upstream sees the package.
"""

from __future__ import annotations

import hashlib
import io
import posixpath
import re
import zipfile
from collections.abc import Collection
from typing import Any

import yaml

SKILL_MD = "SKILL.md"
MAX_DESCRIPTION_LENGTH = 1024

_FRONTMATTER_RE = re.compile(r"\A---\r?\n(.*?)\r?\n---(?:\r?\n)?", re.DOTALL)
_ASCII_WORDS_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


class ArchiveError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _open(archive: bytes) -> zipfile.ZipFile:
    try:
        return zipfile.ZipFile(io.BytesIO(archive))
    except zipfile.BadZipFile as exc:
        raise ArchiveError("invalid_skill_package", "The skill market sent something that is not a zip.") from exc


def _file_path(info: zipfile.ZipInfo) -> str:
    return posixpath.normpath(info.filename.replace("\\", "/").lstrip("/"))


def fingerprint(archive: bytes) -> str:
    """SkillHub's version fingerprint, recomputed from the package itself."""
    with _open(archive) as package:
        lines = sorted(
            (_file_path(info), hashlib.sha256(package.read(info)).hexdigest())
            for info in package.infolist()
            if not info.is_dir()
        )
    digest = hashlib.sha256()
    for path, content_hash in lines:
        digest.update(f"{path}:{content_hash}\n".encode())
    return f"sha256:{digest.hexdigest()}"


def _skill_md_path(paths: Collection[str]) -> str:
    """Where SKILL.md is: at the root, or inside the one folder that wraps everything."""
    if SKILL_MD in paths:
        return SKILL_MD
    wrapped = [path for path in paths if path.count("/") == 1 and path.endswith(f"/{SKILL_MD}")]
    if len(wrapped) == 1:
        return wrapped[0]
    raise ArchiveError("missing_skill_md", "The skill package has no SKILL.md.")


def _split_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    match = _FRONTMATTER_RE.match(text)
    if match is None:
        return {}, text
    try:
        metadata = yaml.safe_load(match.group(1)) or {}
    except yaml.YAMLError as exc:
        raise ArchiveError("invalid_skill_md", "The SKILL.md frontmatter is not valid YAML.") from exc
    if not isinstance(metadata, dict):
        raise ArchiveError("invalid_skill_md", "The SKILL.md frontmatter is not a mapping.")
    return metadata, text[match.end() :]


def read_frontmatter(archive: bytes) -> dict[str, Any]:
    with _open(archive) as package:
        paths = {_file_path(info): info for info in package.infolist() if not info.is_dir()}
        raw = package.read(paths[_skill_md_path(paths)])
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ArchiveError("invalid_skill_md", "SKILL.md is not UTF-8 text.") from exc
    return _split_frontmatter(text.replace("\r\n", "\n"))[0]


def rewrite_identity(archive: bytes, *, name: str, description: str) -> bytes:
    """The same package, with SKILL.md's frontmatter ``name`` and ``description`` replaced."""
    with _open(archive) as package:
        infos = package.infolist()
        paths = {_file_path(info): info for info in infos if not info.is_dir()}
        target = paths[_skill_md_path(paths)]
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as rewritten:
            for info in infos:
                payload = package.read(info)
                if info is target:
                    payload = _rewrite_skill_md(payload, name=name, description=description)
                rewritten.writestr(info, payload)
    return output.getvalue()


def _rewrite_skill_md(payload: bytes, *, name: str, description: str) -> bytes:
    try:
        text = payload.decode("utf-8").replace("\r\n", "\n")
    except UnicodeDecodeError as exc:
        raise ArchiveError("invalid_skill_md", "SKILL.md is not UTF-8 text.") from exc
    metadata, body = _split_frontmatter(text)
    metadata = {**metadata, "name": name, "description": description}
    frontmatter = yaml.safe_dump(metadata, allow_unicode=True, sort_keys=False).strip()
    return f"---\n{frontmatter}\n---\n{body}".encode()


def usable_description(*candidates: object) -> str:
    """The first candidate that is a non-blank string, cut to what upstream accepts."""
    for candidate in candidates:
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()[:MAX_DESCRIPTION_LENGTH]
    raise ArchiveError("missing_skill_description", "The skill has no description in SKILL.md or the market.")


def _ascii_words(value: str) -> str | None:
    lowered = value.strip().lower()
    return lowered if _ASCII_WORDS_RE.fullmatch(lowered) else None


def _valid(name: str) -> bool:
    # Imported here: loading ``skill_management_service`` before ``services.agent`` trips upstream's
    # import cycle between the two, and nothing else in this module needs it.
    from services.skill_management_service import validate_skill_name

    try:
        validate_skill_name(name)
    except ValueError:
        return False
    return True


def local_name(namespace: str, slug: str, taken: Collection[str]) -> str:
    """A free workspace skill name for ``@namespace/slug``.

    Same coordinate, same first choices: the slug, then ``<slug>-<namespace>``, then a digest of
    the coordinate -- so a skill removed and installed again comes back under the name it had.
    """
    digest = hashlib.sha256(f"{namespace}/{slug}".encode()).hexdigest()[:8]
    ascii_slug, ascii_namespace = _ascii_words(slug), _ascii_words(namespace)
    candidates = [
        ascii_slug,
        f"{ascii_slug}-{ascii_namespace}" if ascii_slug and ascii_namespace else None,
        f"{ascii_namespace}-{digest}" if ascii_namespace else None,
        f"skill-{digest}",
        *(f"skill-{digest}-{index}" for index in range(2, 100)),
    ]
    for candidate in candidates:
        if candidate and candidate not in taken and _valid(candidate):
            return candidate
    raise ArchiveError("skill_name_unavailable", "No free skill name is left for this skill.")
