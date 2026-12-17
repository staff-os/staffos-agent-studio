"""使用当前 StaffOS Platform 会话获取授权对象，并复核组织范围。"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from staffos.platform.gateway import StaffOSGatewayClient

from .gateway import DirectoryOrg, DirectoryUser, identifier
from .identity import GatewayCredentials, VerifiedIdentity
from .models import SubjectType

SEARCH_LIMIT = 20


@dataclass(frozen=True)
class Subject:
    type: str
    id: str
    name: str


def within_scope(styles: Iterable[str], identity: VerifiedIdentity) -> bool:
    """Whether any of ``styles`` sits in or below one of the grantor's organizations."""
    own = tuple(identity.org_styles)
    return bool(own) and any(style.startswith(own) for style in styles)


def orgs(client: StaffOSGatewayClient, credentials: GatewayCredentials) -> list[DirectoryOrg]:
    return client.my_orgs(credentials.session_id, credentials.user_agent)


def browse_users(
    client: StaffOSGatewayClient,
    credentials: GatewayCredentials,
    identity: VerifiedIdentity,
    keyword: str,
    *,
    page: int = 0,
    size: int = SEARCH_LIMIT,
) -> tuple[list[DirectoryUser], int]:
    """One page of the people the grantor may pick, optionally matching ``keyword``, and the total.

    The total is the system service's count for the grantor's scope. A row that fails the re-check
    is dropped from the page without being taken off the total, which is what a picker paging
    through it needs: pages stay where the service put them.
    """
    if not identity.org_styles:
        return [], 0
    size = max(1, min(size, SEARCH_LIMIT))
    found, total = client.user_page(
        credentials.session_id,
        credentials.user_agent,
        keyword=keyword.strip() or None,
        start=max(page, 0) * size,
        limit=size,
    )
    return [user for user in found if within_scope(user.org_styles, identity)], total


def resolve_new_subjects(
    client: StaffOSGatewayClient,
    credentials: GatewayCredentials,
    identity: VerifiedIdentity,
    wanted: Iterable[tuple[str, str]],
) -> dict[tuple[str, str], Subject]:
    """Look up subjects being granted for the first time; the ones the grantor cannot see are left out.

    The caller compares the answer with what it asked for and refuses the change if anything is
    missing -- a grantor may only name people and organizations their own scope reaches.
    """
    org_ids: set[str] = set()
    user_ids: set[str] = set()
    for subject_type, subject_id in wanted:
        (org_ids if subject_type == SubjectType.ORG else user_ids).add(identifier(subject_id))

    found: dict[tuple[str, str], Subject] = {}
    if org_ids:
        for org in orgs(client, credentials):
            if org.id in org_ids:
                found[(SubjectType.ORG, org.id)] = Subject(SubjectType.ORG, org.id, org.name)
    if user_ids and identity.org_styles:
        pending = sorted(user_ids)
        while pending:
            batch, pending = pending[:SEARCH_LIMIT], pending[SEARCH_LIMIT:]
            for user in client.users(credentials.session_id, credentials.user_agent, ids=batch, limit=len(batch)):
                if user.id in user_ids and within_scope(user.org_styles, identity):
                    found[(SubjectType.USER, user.id)] = Subject(SubjectType.USER, user.id, user.name)
    return found
