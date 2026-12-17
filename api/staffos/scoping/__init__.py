"""
Data scoping -- a second partition, below the tenant, along resource ownership.

Upstream partitions everything by ``tenant_id`` and stops there: every member of a workspace
sees every app in it, and anyone holding an app id can open its orchestration, logs and API
keys. That fits a team-sized workspace. In an enterprise deployment a workspace is a *unit*,
not a team, so the app list is everyone's apps at once and nothing stops one member editing
another's agent.

This package adds the missing cut. Registration of the handlers happens on import; see
``visibility`` for the ownership rule and ``extensions/ext_staffos.py`` for the wiring.
"""

from staffos.scoping import visibility  # importing is what registers the hook handlers

__all__ = ["visibility"]
