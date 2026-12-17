"""
Skill market -- installing workspace skills from a SkillHub registry, and updating them later.

SkillHub is the upstream repository; the workspace skills upstream Dify already has are where
packages are installed to. Nothing about how an Agent uses a skill changes: an installed skill is
an ordinary workspace skill with a published version. See docs/staffos/skill-market-integration.md.

SkillHub is reached as the signed-in person, never as a service: every call carries the person's
StaffOS Platform session to the configured SkillHub route, where it must be verified before use.
What a person can find and
download is SkillHub's decision -- its function codes and skill ACLs -- and whether they may put
it into this workspace is this console's, by the rules every other skill follows here.

Pieces, each a module here:

``client``   the only code that talks to SkillHub (search, detail, resolve, download, check-updates)
``archive``  what is done to a downloaded package: fingerprint check, local name, SKILL.md rewrite
``service``  install, update and the update check, on top of upstream's ``SkillManagementService``
``models``   the one table: which SkillHub version each installed skill came from

Turned on with ``STAFFOS_SKILL_MARKET_ENABLED``, under ``STAFFOS_PLATFORM_ENABLED``: the
endpoints are on the portal-access blueprint and every one needs a portal session.
"""

from __future__ import annotations

from configs import dify_config
from staffos.platform import enabled as platform_enabled
from staffos.platform import gateway_url

# 技能市场默认使用网关上单独配置的产品路由。
GATEWAY_ROUTE = "/skillhub"

# The tag every installed skill carries, so the skill list can be narrowed to them.
MARKET_TAG = "技能市场"

HTTP_TIMEOUT_SECONDS = 15.0


def enabled() -> bool:
    """Read per call, so importing this package can never be what turns the feature on."""
    return platform_enabled() and bool(dify_config.STAFFOS_SKILL_MARKET_ENABLED)


def market_url() -> str:
    """Where this service reaches SkillHub, server to server. Never derived from the request."""
    return dify_config.STAFFOS_SKILL_MARKET_URL or f"{gateway_url()}{GATEWAY_ROUTE}"
