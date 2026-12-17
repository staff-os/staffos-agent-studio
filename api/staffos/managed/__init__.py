"""Managed Agents: server-owned agent sessions with a persisted event history.

The design and the reasoning behind each choice live in
`docs/staffos/managed-agents-comparison.md`. In short: the control plane (this package) owns
session state and the event ledger, the execution plane (Dify Agent) stays a stateless runner
that resumes from snapshots, and the sandbox plane (the StaffOS Sandbox Gateway) only ever sees
opaque ids.

Importing this package pulls in `models`, which is what puts the tables into `Base.metadata`.
That import is unconditional in `extensions/ext_staffos.py` on purpose -- see the note in
`models.py` about why the schema must not follow the feature switch.
"""

from . import models

__all__ = ["models"]
