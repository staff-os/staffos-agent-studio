"""Enterprise endpoints that the console frontend calls, mounted under ``/console/api``.

Two blueprints rather than one, and this is the deliberate part: the rest of the enterprise layer
lives under ``STAFFOS_API_URL_PREFIX`` (see ``controllers/staffos/__init__.py``) precisely so it can
never collide with an upstream route. These do not, because being on the console prefix is what
they are for:

* ``web/service/base.ts`` prefixes every console call with ``API_PREFIX`` (``/console/api``). A
  path under it is reachable with the frontend's existing ``get()`` -- bearer header, 401 refresh,
  re-login redirect and error toasts all inherited. Off it, the frontend would need a second HTTP
  client that reimplements those four behaviours, and would get the refresh path subtly wrong.
* ``app_factory._LICENSE_GATED_SURFACES`` gates every ``/console/api/`` path behind a valid
  enterprise licence. An unlicensed deployment should not serve these either, and sitting here
  means that holds without an entry in the exemption list.

Same reasoning as ``controllers/staffos_sso``, which is on the console prefix for the related
reason that upstream's sign-in page calls fixed paths under it.

The blueprint name matters beyond routing: ``extensions/ext_login.py`` decides whether to
authenticate a request by ``request.blueprint``, so ``"staffos_console"`` is listed there (see the
injection-point ledger). Renaming it here silently turns every endpoint below into a 401.
"""

from flask import Blueprint
from flask_restx import Namespace

from libs.external_api import ExternalApi

bp = Blueprint("staffos_console", __name__, url_prefix="/console/api/staffos")

api = ExternalApi(
    bp,
    version="1.0",
    title="StaffOS Console API",
    description="Enterprise console endpoints. Not part of upstream Dify.",
)

console_ns = Namespace("staffos_console", description="Enterprise console operations", path="/")

# The route modules come after ``console_ns`` on purpose: each registers its resources on it as
# it is imported, so they cannot sit at the top of the file.
# ruff: noqa: E402
from . import agent_quality_api as _agent_quality_api
from . import agent_traces_api as _agent_traces_api
from . import audit_api as _audit_api
from . import home as _home
from . import invocations_api as _invocations_api
from . import managed_automation as _managed_automation
from . import managed_environments as _managed_environments
from . import managed_sessions as _managed_sessions
from . import managed_tokens as _managed_tokens
from . import migration_api as _migration_api
from . import ops as _ops

api.add_namespace(console_ns)

__all__ = [
    "_agent_quality_api",
    "_agent_traces_api",
    "_audit_api",
    "_home",
    "_invocations_api",
    "_managed_automation",
    "_managed_environments",
    "_managed_sessions",
    "_managed_tokens",
    "_migration_api",
    "_ops",
    "api",
    "bp",
    "console_ns",
]
