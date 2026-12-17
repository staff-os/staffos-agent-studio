"""The extension is loaded whenever any enterprise switch is on, not only the extension layer."""

from __future__ import annotations

from collections.abc import Callable

import pytest

from extensions import ext_staffos


@pytest.mark.parametrize(
    ("extension", "portal_access", "scoping", "plugins", "audit", "telemetry", "expected"),
    [
        (False, False, False, False, False, False, False),
        (True, False, False, False, False, False, True),
        (False, True, False, False, False, False, True),
        (False, False, True, False, False, False, True),
        (False, False, False, True, False, False, True),
        (False, False, False, False, True, False, True),
        (False, False, False, False, False, True, True),
    ],
)
def test_app_factory_loads_the_extension_for_any_switch(
    config_overrides: Callable[..., None],
    extension: bool,
    portal_access: bool,
    scoping: bool,
    plugins: bool,
    audit: bool,
    telemetry: bool,
    expected: bool,
):
    config_overrides(
        STAFFOS_EXTENSION_ENABLED=extension,
        STAFFOS_PLATFORM_ENABLED=portal_access,
        STAFFOS_DATA_SCOPING_ENABLED=scoping,
        STAFFOS_PLUGIN_PERMISSION_HARDENED=plugins,
        STAFFOS_AUDIT_LOG_ENABLED=audit,
        STAFFOS_TELEMETRY_EXPORT_ENABLED=telemetry,
    )
    assert ext_staffos.is_enabled() is expected


def test_portal_access_refuses_to_run_beside_rbac(config_overrides: Callable[..., None]):
    config_overrides(STAFFOS_PLATFORM_ENABLED=True, RBAC_ENABLED=True)
    with pytest.raises(RuntimeError, match="RBAC_ENABLED"):
        ext_staffos._register_portal_access(None)  # type: ignore[arg-type]
