"""Turning a verified gateway identity into a Dify account in the workspace.

**门户账号按 StaffOS IAM 用户 ID 绑定。** 先前门户的同号账号保持隔离。
没有 StaffOS 绑定的用户通过现有开户流程加入工作空间。

**Email is synthesised, and moved aside on collision.** Dify accounts need an address; the
gateway's own is nullable and not unique, so one is built from the unique user name
(``<name>@staffos.invalid``). An existing account sitting on that address is not evidence of being the
same person -- it may be a colleague with the same name, or the administrator account the
deployment was set up with -- so the newcomer gets ``<name>.u<id>@`` instead of adopting it.

**Registration is not self-service sign-up.** Upstream refuses to create accounts while
ALLOW_REGISTER is off, a flag that answers "may a stranger sign themselves up". The gateway has
already established this person is staff, so the account is created through the same call setup
uses for the first administrator, which skips that question and still enforces seat limits.

**One workspace.** This build hides the workspace switcher: the workspace is the oldest active
one, the first administrator's. People join it as ``editor``, or ``admin`` when their portal-access
roles carry ``agentstudio:workspace:admin``. The role is brought back in line every time the
identity is freshly verified, in both directions, so revoking the function in portal-access revokes
the role here. The workspace owner is never touched.
"""

from __future__ import annotations

import logging
import re
import secrets
from collections.abc import Iterator

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.db.session_factory import get_session_maker
from extensions.ext_application_services import application_services
from extensions.ext_redis import redis_client
from libs.datetime_utils import naive_utc_now
from machinery.context import RequestContext
from models import Account, Tenant, TenantAccountJoin
from models.account import AccountIntegrate, AccountStatus, TenantAccountRole, TenantStatus
from repositories.account_integration_repository import SQLAlchemyAccountIntegrationRepository

from . import EMAIL_DOMAIN, provider
from .identity import VerifiedIdentity
from .policy import WORKSPACE_ADMIN_FUNCTION_CODE

logger = logging.getLogger(__name__)

# RFC 5321 dot-atom characters. A user name outside this set cannot be an email local-part, and
# replacing characters would map two distinct names onto one address -- so the id is used instead.
_DOT_ATOM = re.compile(r"^[A-Za-z0-9!#$%&'*+\-/=?^_`{|}~.]+$")
_RANDOM_ATTEMPTS = 8
_INTERFACE_LANGUAGE = "zh-Hans"


class ProvisioningError(Exception):
    """No account could be produced for a verified identity. The message is for the log."""


def linked_account_id(external_user_id: str) -> str | None:
    return SQLAlchemyAccountIntegrationRepository(get_session_maker()).find_account_id(
        provider=provider(), open_id=external_user_id
    )


def linked_open_id(session: Session, account_id: str) -> str | None:
    return session.scalar(
        sa.select(AccountIntegrate.open_id).where(
            AccountIntegrate.account_id == account_id, AccountIntegrate.provider == provider()
        )
    )


def ensure_account(identity: VerifiedIdentity, *, ip_address: str | None) -> Account:
    """The account for this identity, created and placed in the workspace if need be.

    Serialised per gateway user, so two tabs signing in at once cannot both create an account.
    """
    with redis_client.lock(f"staffos:portal_access:provision:{provider()}:{identity.external_user_id}", timeout=30):
        with get_session_maker()() as session:
            account_id = linked_account_id(identity.external_user_id)
            if account_id is None:
                account = _create_account(session, identity, ip_address)
            else:
                account = session.get(Account, account_id)
                if account is None:
                    raise ProvisioningError(f"gateway user {identity.external_user_id} links to a missing account")
            if account.status in (AccountStatus.BANNED, AccountStatus.CLOSED):
                raise ProvisioningError(f"account {account.id} is {account.status}")
            if account.status != AccountStatus.ACTIVE:
                account.status = AccountStatus.ACTIVE
                account.initialized_at = account.initialized_at or naive_utc_now()
            sync_membership(session, account, identity)
            session.commit()
            session.refresh(account)
            session.expunge(account)
            return account


def sync_membership(session: Session, account: Account, identity: VerifiedIdentity) -> None:
    """Put the account in the workspace with the role its portal-access functions call for."""
    wanted = (
        TenantAccountRole.ADMIN
        if WORKSPACE_ADMIN_FUNCTION_CODE in identity.function_codes
        else TenantAccountRole.EDITOR
    )
    join = session.scalar(sa.select(TenantAccountJoin).where(TenantAccountJoin.account_id == account.id).limit(1))
    if join is None:
        tenant = _workspace(session)
        if tenant is None:
            raise ProvisioningError("no active workspace to join")
        application_services().workspaces.members.join_member(
            workspace_id=tenant.id,
            account_id=account.id,
            email=account.email,
            role=wanted,
            operator_account_id=None,
        )
        application_services().workspaces.management.switch(
            RequestContext(request_id="", trace_id=None, account_id=account.id, active_workspace_id=tenant.id),
            tenant.id,
        )
        logger.info("gateway user %s joined workspace %s as %s", identity.external_user_id, tenant.id, wanted)
        return
    if join.role in {TenantAccountRole.OWNER, wanted}:
        return
    logger.info(
        "gateway user %s role in workspace %s changes from %s to %s",
        identity.external_user_id,
        join.tenant_id,
        join.role,
        wanted,
    )
    join.role = wanted


def sync_account_role(account_id: str, identity: VerifiedIdentity) -> None:
    """``sync_membership`` for an account outside any session the caller holds."""
    with get_session_maker()() as session:
        account = session.get(Account, account_id)
        if account is not None:
            sync_membership(session, account, identity)
            session.commit()


def _workspace(session: Session) -> Tenant | None:
    return session.scalars(
        sa.select(Tenant).where(Tenant.status == TenantStatus.NORMAL).order_by(Tenant.created_at.asc()).limit(1)
    ).first()


def _create_account(session: Session, identity: VerifiedIdentity, ip_address: str | None) -> Account:
    email = _free_email(session, identity)
    # is_setup: the one creation path upstream does not gate on ALLOW_REGISTER. Seat limits and
    # the rest of create_account still apply. See the module docstring.
    snapshot = application_services().accounts.lifecycle.create_account(
        email=email,
        name=identity.display_name,
        interface_language=_INTERFACE_LANGUAGE,
        is_setup=True,
        ip_address=ip_address,
        initialized=True,
    )
    account = session.get(Account, snapshot.id)
    if account is None:
        raise ProvisioningError("created account could not be loaded")
    account.status = AccountStatus.ACTIVE
    account.initialized_at = naive_utc_now()
    session.commit()
    SQLAlchemyAccountIntegrationRepository(get_session_maker()).link(
        account.id, provider=provider(), open_id=identity.external_user_id
    )
    logger.info("created account %s for gateway user %s", email, identity.external_user_id)
    return account


def synthesised_email(identity: VerifiedIdentity) -> str:
    name = identity.user_name.strip()
    if name and _DOT_ATOM.fullmatch(name) and not name.startswith(".") and not name.endswith("."):
        local = name
    else:
        local = f"u{identity.external_user_id}"
    return f"{local}@{EMAIL_DOMAIN}"


def _free_email(session: Session, identity: VerifiedIdentity) -> str:
    def taken(address: str) -> bool:
        return application_services().accounts.lifecycle.get_account_by_email_with_case_fallback(address) is not None

    email = synthesised_email(identity)
    if not taken(email):
        return email
    for candidate in _candidate_emails(email, identity.external_user_id):
        if not taken(candidate):
            logger.warning(
                "%s already belongs to another account; gateway user %s is provisioned as %s",
                email,
                identity.external_user_id,
                candidate,
            )
            return candidate
    raise ProvisioningError(f"no free address for gateway user {identity.external_user_id}")


def _candidate_emails(email: str, user_id: str) -> Iterator[str]:
    local, _, domain = email.rpartition("@")
    tag = re.sub(r"[^A-Za-z0-9]", "", user_id) or "x"
    yield f"{local}.u{tag}@{domain}"
    for _ in range(_RANDOM_ATTEMPTS):
        yield f"{local}.u{tag}.{secrets.token_hex(3)}@{domain}"
