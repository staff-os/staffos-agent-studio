"""The audit log: who did what in the console, every sign-in and sign-out, every web app visit
turned away. ``STAFFOS_AUDIT_LOG_ENABLED``; see ``docs/staffos/audit-log.md``.

``recorder`` decides what is written, ``query`` reads it back for the console, ``tasks`` purges
it past ``STAFFOS_AUDIT_LOG_RETENTION_DAYS``.
"""
