"""Local Agent traces: every collected Agent run's execution tree, kept in this deployment.

* ``collection`` -- the three hooks into upstream's trace collection, and why there are three.
* ``store``      -- writing an assembled tree down with its totals, and the retention purge.
* ``lookup``     -- from a message, workflow run or node execution to its trace, for the console.
* ``content_window`` -- the per-app, time-limited permission to keep content while debugging.
* ``tasks``      -- the daily purge.

See ``docs/staffos/agent-traces.md``.
"""
