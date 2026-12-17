"""Replacing a workspace skill's draft with a package, keeping the skill's own identity.

Shared by resource migration (``staffos.migration.importer``) and the skill market
(``staffos.skill_market.service``): both bring a package from somewhere else into a skill that
already exists here, under a name of this workspace's choosing.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING

from sqlalchemy import select

from core.db.session_factory import session_factory
from models.skill import Skill

if TYPE_CHECKING:
    # Type-only: loading ``skill_management_service`` before ``services.agent`` trips upstream's
    # import cycle between the two, and the resource migration importer imports this module first.
    from services.skill_management_service import SkillManagementService


def restore_skill_draft(
    service: SkillManagementService,
    *,
    tenant_id: str,
    account_id: str,
    skill_id: str,
    archive: bytes,
    display_name: str,
    description: str,
) -> str:
    """保留目标技能名称，以包替换草稿并返回名称。

    解析归档后先把 SKILL.md 改为目标身份，避免副本恢复源名称触发唯一约束；
    文件存储、旧草稿替换及失败清理由上游统一处理，已发布版本保持不变。
    """
    with session_factory.create_session() as session:
        skill = session.scalar(select(Skill).where(Skill.id == skill_id, Skill.tenant_id == tenant_id))
        if skill is None:
            raise LookupError("技能不存在")
        # 先改包中的身份，再交给上游替换草稿；复用其二进制去重、失败清理和事务处理。
        from services.skill_management_service import SkillDraftTreeItemPayload

        contents = service._read_skill_archive(archive_bytes=archive)
        identity = Skill(name=skill.name, display_name=display_name, description=description or skill.description)
        text = service._sync_skill_md_text(identity, contents.skill_md_content)
        entries = tuple(
            entry.model_copy(update={"content": text})
            if isinstance(entry, SkillDraftTreeItemPayload) and entry.path == "SKILL.md"
            else entry
            for entry in contents.entries
        )
        contents = replace(contents, entries=entries, skill_md_content=text)
        service._replace_draft_from_archive(session, skill=skill, user_id=account_id, contents=contents)
        return skill.name
