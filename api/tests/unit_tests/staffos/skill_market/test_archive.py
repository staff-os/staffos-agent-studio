"""What a SkillHub package goes through before upstream sees it."""

from __future__ import annotations

import io
import zipfile

import pytest

from staffos.skill_market import archive
from tests.unit_tests.staffos.skill_market.support import package, skill_md, skillhub_fingerprint


def _read(data: bytes, path: str) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as zipped:
        return zipped.read(path).decode()


class TestFingerprint:
    def test_matches_skillhub_for_the_same_files_in_any_order(self):
        files = {"SKILL.md": skill_md("code-review"), "scripts/run.sh": "echo hi\n", "staffos-skill-hub.json": "{}"}
        reordered = dict(reversed(list(files.items())))

        assert archive.fingerprint(package(files)) == skillhub_fingerprint(files)
        assert archive.fingerprint(package(reordered)) == skillhub_fingerprint(files)

    def test_a_changed_file_changes_it(self):
        files = {"SKILL.md": skill_md("code-review")}

        assert archive.fingerprint(package({**files, "a.txt": "x"})) != skillhub_fingerprint(files)

    def test_not_a_zip_is_refused(self):
        with pytest.raises(archive.ArchiveError) as raised:
            archive.fingerprint(b"not a zip")
        assert raised.value.code == "invalid_skill_package"


class TestFrontmatter:
    def test_read_at_the_root_or_in_one_wrapping_folder(self):
        assert archive.read_frontmatter(package({"SKILL.md": skill_md("a-b")}))["name"] == "a-b"
        assert archive.read_frontmatter(package({"wrap/SKILL.md": skill_md("c-d")}))["name"] == "c-d"

    def test_a_package_without_skill_md_is_refused(self):
        with pytest.raises(archive.ArchiveError) as raised:
            archive.read_frontmatter(package({"README.md": "hi"}))
        assert raised.value.code == "missing_skill_md"

    def test_rewrite_sets_name_and_description_and_keeps_the_rest(self):
        original = package(
            {
                "SKILL.md": "---\nname: Code Review\nversion: 1.2.0\nlicense: MIT\n---\n# 步骤\n",
                "scripts/run.sh": "echo hi\n",
            }
        )

        rewritten = archive.rewrite_identity(original, name="code-review", description="评审代码")

        text = _read(rewritten, "SKILL.md")
        assert text.startswith("---\nname: code-review\nversion: 1.2.0\nlicense: MIT\ndescription: 评审代码\n---\n")
        assert text.endswith("# 步骤\n")
        assert _read(rewritten, "scripts/run.sh") == "echo hi\n"

    def test_rewrite_adds_frontmatter_where_there_was_none(self):
        rewritten = archive.rewrite_identity(package({"SKILL.md": "# Body\n"}), name="x-y", description="d")

        assert archive.read_frontmatter(rewritten) == {"name": "x-y", "description": "d"}

    def test_usable_description_takes_the_first_non_blank_and_cuts_it(self):
        assert archive.usable_description(None, "  ", " market ") == "market"
        assert len(archive.usable_description("x" * 2000)) == archive.MAX_DESCRIPTION_LENGTH
        with pytest.raises(archive.ArchiveError):
            archive.usable_description(None, "")


class TestLocalName:
    def test_the_slug_when_it_is_a_valid_free_name(self):
        assert archive.local_name("team", "code-review", set()) == "code-review"

    def test_the_slug_with_its_namespace_when_the_slug_is_taken(self):
        assert archive.local_name("team", "code-review", {"code-review"}) == "code-review-team"

    def test_a_stable_digest_for_names_that_cannot_be_used(self):
        first = archive.local_name("团队", "代码评审", set())
        assert first.startswith("skill-")
        assert archive.local_name("团队", "代码评审", set()) == first
        assert archive.local_name("团队", "代码评审", {first}) == f"{first}-2"

    def test_slugs_upstream_refuses_fall_through(self):
        # Underscores and double hyphens are not skill names upstream.
        for slug in ("code_review", "a--b"):
            name = archive.local_name("team", slug, set())
            assert name.startswith("team-")
            assert slug not in name
