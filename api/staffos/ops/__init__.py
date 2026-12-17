"""Operations overview: the state of every app and agent in a workspace, for its administrators.

The console has a per-app overview and a per-agent monitoring page, and an enterprise home page
built around one person's work. None of them answers the administrator's question -- is the
platform healthy, and which of the things running on it need me -- without opening each app in
turn. This package is the data behind the page that does (`/ops`, `web/staffos/ops/`).

Two paths, by how fresh the answer has to be:

* ``rollup`` / ``tasks`` fold finished runs into ``staffos_ops_hourly_stats`` every five minutes;
  everything with a time range reads that table.
* ``live`` and ``probe`` answer "right now" at request time, cached for seconds.

``alerts`` turns both into the list of things that need attention, and ``service`` is what the
controller calls. Design: docs/staffos/ops-overview.md.
"""

from .service import OpsRange, OpsService

__all__ = ["OpsRange", "OpsService"]
