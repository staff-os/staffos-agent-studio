"""Console-facing sign-in through the portal-access gateway session.

Unlike the rest of the enterprise layer, these routes cannot live under
``STAFFOS_API_URL_PREFIX``: their paths are fixed by the frontend. ``web/service/sso.ts`` calls
``/enterprise/sso/oauth2/login`` relative to ``API_PREFIX``, which resolves to
``/console/api/enterprise/sso/oauth2/login``. That path is part of upstream's SSO contract, so
matching it is what lets the stock sign-in page drive this integration with no frontend changes.

It is a blueprint of its own rather than a namespace added to upstream's ``console_ns``: a
separate blueprint is registered from one place we own, whereas attaching to ``console_ns`` would
depend on flask-restx accepting a namespace added after ``controllers.console`` finished
importing -- a dependency on upstream's import order, which is exactly the kind of thing an
upstream refactor breaks silently.

Note on license gating: ``app_factory`` gates every ``/console/api/`` path when the deployment
edition is ENTERPRISE and the license is invalid. These routes are deliberately *not* exempted --
signing in to an unlicensed enterprise deployment should fail, and exempting them would mean
editing ``app_factory``, adding an injection point for no gain.
"""

from flask import Blueprint

from libs.external_api import ExternalApi

bp = Blueprint("staffos_sso", __name__, url_prefix="/console/api/enterprise/sso")

api = ExternalApi(
    bp,
    version="1.0",
    title="StaffOS SSO API",
    description="Sign-in through the portal-access gateway session, on upstream's enterprise SSO paths.",
)

from . import oauth2 as _oauth2

api.add_namespace(_oauth2.ns)

__all__ = [
    "_oauth2",
    "api",
    "bp",
]
