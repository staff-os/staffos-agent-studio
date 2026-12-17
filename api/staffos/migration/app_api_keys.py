"""随迁移包导出和恢复应用的 Service API Key。"""

import json
from dataclasses import dataclass

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from core.db.session_factory import session_factory
from extensions.ext_redis import redis_client
from models.agent import Agent, AgentScope, AgentStatus
from models.enums import ApiTokenType
from models.model import ApiToken, App
from services.api_token_service import ApiTokenCache

from .package import PackageReader, PackageResource, PackageWriter, ResourceType


@dataclass(frozen=True)
class RestoredAppKeys:
    added: int
    conflicts: int


def export_app_api_keys(session: Session, writer: PackageWriter, app: App) -> str | None:
    # 旧版应用 Key 没有 tenant_id，归属由已经按工作空间校验过的 App 确定。
    values = sorted(
        set(
            session.scalars(
                select(ApiToken.token).where(
                    ApiToken.app_id == app.id,
                    ApiToken.type == ApiTokenType.APP,
                    or_(ApiToken.tenant_id == app.tenant_id, ApiToken.tenant_id.is_(None)),
                )
            )
        )
    )
    if not values:
        return None
    return writer.add_file(name="app-api-keys.json", payload=json.dumps(values).encode(), mime_type="application/json")


def read_app_api_keys(reader: PackageReader, resource: PackageResource) -> tuple[str, ...]:
    digest = resource.app_api_keys_file
    if not reader.manifest.options.include_secrets or digest is None:
        return ()
    payload = reader.read_file(digest)
    if payload is None:
        raise ValueError("迁移包缺少应用 API Key 文件")
    try:
        values = json.loads(payload)
    except ValueError:
        raise ValueError("迁移包中的应用 API Key 文件无效") from None
    if not isinstance(values, list) or any(
        not isinstance(value, str)
        or not 1 <= len(value) <= 255
        or not value.isascii()
        or not value.isprintable()
        or any(char.isspace() for char in value)
        for value in values
    ):
        raise ValueError("迁移包中的应用 API Key 文件无效")
    return tuple(dict.fromkeys(values))


def restore_app_api_keys(
    *, tenant_id: str, resource_type: ResourceType, target_id: str, keys: tuple[str, ...]
) -> RestoredAppKeys:
    added = 0
    conflicts = 0
    valid_keys: list[str] = []
    try:
        # Service API 先按 Key 查应用，不按工作空间查。跨工作空间的并发导入也要串行检查归属。
        with (
            redis_client.lock("resource_migration:app_api_keys", timeout=120, blocking_timeout=30),
            session_factory.create_session() as session,
            session.begin(),
        ):
            target_app = select(App.id).where(App.tenant_id == tenant_id)
            if resource_type == ResourceType.AGENT:
                target_app = target_app.join(Agent, Agent.app_id == App.id).where(
                    Agent.id == target_id,
                    Agent.tenant_id == tenant_id,
                    Agent.scope == AgentScope.ROSTER,
                    Agent.status == AgentStatus.ACTIVE,
                )
            else:
                target_app = target_app.where(App.id == target_id)
            app_id = session.scalar(target_app.with_for_update())
            if app_id is None:
                raise LookupError
            for key in keys:
                matches = session.scalars(select(ApiToken).where(ApiToken.token == key)).all()
                if matches:
                    if len(matches) != 1 or (
                        matches[0].app_id != app_id
                        or matches[0].tenant_id not in (tenant_id, None)
                        or matches[0].type != ApiTokenType.APP
                        or matches[0].token != key
                    ):
                        conflicts += 1
                        continue
                else:
                    session.add(ApiToken(app_id=app_id, tenant_id=tenant_id, type=ApiTokenType.APP, token=key))
                    added += 1
                valid_keys.append(key)
    except Exception:
        # 数据库异常可能包含 SQL 参数，任务日志只记录概括信息。
        raise RuntimeError("应用配置已导入，但写入应用 API Key 失败，请重试导入") from None

    # 提交后清理目标环境中可能存在的未命中缓存。
    for key in valid_keys:
        ApiTokenCache.delete(key, ApiTokenType.APP)
    return RestoredAppKeys(added=added, conflicts=conflicts)
