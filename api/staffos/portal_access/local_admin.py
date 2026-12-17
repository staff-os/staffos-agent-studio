"""Local administrators: the accounts that may still sign in with a password while portal-access is on.

With portal-access on, the portal session is the only way in, and every console request is checked
against it (``guard``). That leaves no way into the console when it is the integration itself that
needs looking at: the deployment's own owner, a local account no gateway user is linked to, would
be signed out on its first request, and turning the switch off to get in changes sign-in for
everyone.

So one way in is left open, without a setting of its own. A local administrator is an account
that

* no gateway user is linked to -- an account that is somebody's portal account is that person, and
  stays bound to their portal session whatever its role; and
* is owner or admin of a workspace -- which, with portal-access on, only the account created at
  install and accounts a local administrator promoted can be: gateway users are always linked.

Such an account may sign in with its email and password through the sign-in page's ``?local=1``
entry, is let through the per-request check without a portal session, and signs out without
signing anyone out of the portal. Every other email is refused at the password sign-in, even
with the right password.

It bypasses everything the portal decides -- disabling, expiry and function codes -- and is
governed by its workspace role alone, as it would be with portal-access off. Keep these accounts
few, and their passwords strong.
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.orm import Session

from core.db.session_factory import get_session_maker
from models import Account, TenantAccountJoin
from models.account import AccountIntegrate, TenantAccountRole

from . import enabled

_ADMIN_ROLES = (TenantAccountRole.OWNER, TenantAccountRole.ADMIN)
# External bindings beyond Dify's built-in social providers are portal identities.
_BUILT_IN_SOCIAL_PROVIDERS = ("github", "google")


def holds_admin_role(session: Session, account_id: str) -> bool:
    """Owner or admin of some workspace. Says nothing about links; the caller checks those."""
    joined = session.scalar(
        sa.select(TenantAccountJoin.id)
        .where(TenantAccountJoin.account_id == account_id, TenantAccountJoin.role.in_(_ADMIN_ROLES))
        .limit(1)
    )
    return joined is not None


def is_local_admin(session: Session, account_id: str) -> bool:
    """Allow workspace administrators without a current or historical portal binding."""
    linked = session.scalar(
        sa.select(AccountIntegrate.id)
        .where(AccountIntegrate.account_id == account_id, AccountIntegrate.provider.not_in(_BUILT_IN_SOCIAL_PROVIDERS))
        .limit(1)
    )
    return linked is None and holds_admin_role(session, account_id)


def password_login_allowed(email: str) -> bool:
    """With portal-access off this is not ours to decide; with it on, only local administrators.

    Matches the accounts the password sign-in will try (the email as typed and lower-cased), and
    requires every one of them to qualify, so the sign-in cannot land on one that does not.
    """
    if not enabled():
        return True
    candidates = {email, email.lower()}
    with get_session_maker()() as session:
        account_ids = session.scalars(sa.select(Account.id).where(Account.email.in_(candidates))).all()
        return bool(account_ids) and all(is_local_admin(session, account_id) for account_id in account_ids)
