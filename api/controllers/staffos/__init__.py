"""
Enterprise blueprint.

Kept strictly separate from upstream blueprints. Upstream owns /console/api, /api, /v1,
/inner/api, /files, /mcp and /triggers; everything added here lives under
``STAFFOS_API_URL_PREFIX`` (default /staffos/api) so a new upstream route can never collide
with an enterprise one.

The prefix is read at import time from configuration rather than hard-coded, because
``app_factory`` gates a request on its path prefix (see ``_LICENSE_GATED_SURFACES``); a
deployment that needs the enterprise API to sit behind a different prefix can move it without
touching upstream code.
"""

from flask import Blueprint
from flask_restx import Namespace

from configs import dify_config
from libs.external_api import ExternalApi

bp = Blueprint("staffos", __name__, url_prefix=dify_config.STAFFOS_API_URL_PREFIX)

api = ExternalApi(
    bp,
    version="1.0",
    title="StaffOS API",
    description="Enterprise-specific APIs. Not part of upstream Dify.",
)

staffos_ns = Namespace("staffos", description="Enterprise operations", path="/")

from . import health as _health
from . import sandbox_bindings as _sandbox_bindings
from .public_api import public_ns

api.add_namespace(staffos_ns)
# The public Managed Agents surface rides this blueprint rather than one of its own -- see
# `controllers/staffos/public_api.py` for why that is a decision and not a shortcut. Its own
# handlers decide whether to answer, so registering it here unconditionally costs nothing on a
# deployment that has the surface switched off.
api.add_namespace(public_ns)

__all__ = [
    "_health",
    "_sandbox_bindings",
    "api",
    "bp",
    "staffos_ns",
    "public_ns",
]
