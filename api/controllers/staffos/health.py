"""Liveness probe for the enterprise layer.

Exists so the blueprint is never empty (an ``ExternalApi`` with no namespace member is easy to
register wrongly and never notice) and so a deployment can assert that the extension layer was
actually loaded, rather than silently skipped by ``ext_staffos.is_enabled``.
"""

from flask_restx import Resource

from configs import dify_config
from controllers.staffos import staffos_ns
from staffos import hooks


@staffos_ns.route("/health")
class StaffOSHealth(Resource):
    @staffos_ns.doc("staffos_health")
    @staffos_ns.doc(description="Report that the StaffOS extension layer is loaded.")
    def get(self):
        return {
            "status": "ok",
            "branding_enabled": dify_config.STAFFOS_BRANDING_ENABLED,
            "hooks": hooks.registered(),
        }, 200
