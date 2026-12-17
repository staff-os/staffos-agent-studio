"""
StaffOS enterprise layer.

Everything under this package is enterprise code that upstream never touches, so it can never
produce a merge conflict. Changes to *upstream* files are restricted to the entries recorded in
``docs/staffos/injection-points.md`` and are always append-only: a line in a registry, a mixin in a base
class list, an item in an extension manifest.

Layout::

    staffos/
        hooks.py        in-process hook registry, the seam upstream services are extended through
        platform/       StaffOS Platform gateway, manifest and service discovery

The blueprint lives in ``controllers/staffos/`` and the wiring in ``extensions/ext_staffos.py``,
because Flask discovery expects those locations.

Do not name anything here ``enterprise``: upstream already owns that package name for its
closed-source edition, and shadowing it breaks imports in a way that is hard to diagnose.
"""
