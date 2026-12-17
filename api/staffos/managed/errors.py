"""Domain errors of the Managed Agents surface.

Each carries the HTTP status the controller should translate it into, so the mapping lives with
the rule that produces it instead of in a chain of ``except`` clauses that has to be kept in
sync with this module.

``reason`` is a stable machine-readable string. Clients branch on it; the human-readable
message is free to change.
"""

from __future__ import annotations


class ManagedAgentsError(Exception):
    """Base class. ``status``, ``reason`` and ``headers`` are what the controller serialises."""

    status = 500
    reason = "internal_error"
    #: Response headers this error requires to be a well-formed one -- a 401 needs
    #: ``WWW-Authenticate``, a 429 needs ``Retry-After``. Empty for the errors whose status code
    #: says everything there is to say. Kept on the error rather than at the call site so that a
    #: second surface serving the same error cannot serve it with the headers missing.
    headers: dict[str, str] = {}

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class SessionNotFoundError(ManagedAgentsError):
    status = 404
    reason = "session_not_found"


class AgentNotFoundError(ManagedAgentsError):
    status = 404
    reason = "agent_not_found"


class EnvironmentNotFoundError(ManagedAgentsError):
    status = 404
    reason = "environment_not_found"


class SessionBusyError(ManagedAgentsError):
    """A turn is already in flight.

    Both reference products land here, by different routes: Qoder rejects the send outright,
    Claude accepts it as mid-turn steering. We reject, because steering requires the agent loop
    to accept an injected user turn mid-run and this runtime does not yet.
    """

    status = 409
    reason = "session_busy"


class SessionTerminatedError(ManagedAgentsError):
    status = 409
    reason = "session_terminated"


class EventTypeNotAcceptedError(ManagedAgentsError):
    """The caller sent an event type only the platform may emit.

    Refused rather than ignored: an ``agent.message`` accepted from outside is indistinguishable
    from a real one once it is in the history, and the history is what audits read.
    """

    status = 400
    reason = "event_type_not_accepted"


class InvalidEventError(ManagedAgentsError):
    status = 400
    reason = "invalid_event"


class SessionBudgetReachedError(ManagedAgentsError):
    """The session has spent its budget and will not start more work.

    409 rather than 402: nothing about the request is wrong and nothing about payment is being
    asked for -- the session is simply in a state that accepts no more turns, which is the same
    thing ``session_busy`` says about a different state. The session is still readable, and
    raising or removing its budget makes it usable again.
    """

    status = 409
    reason = "budget_reached"


class InvalidBudgetError(ManagedAgentsError):
    """The budget document is malformed -- see staffos/managed/budget.py for the shape."""

    status = 400
    reason = "invalid_budget"


class BudgetNotAttachableError(ManagedAgentsError):
    """A budget can be changed or removed, but not added after creation.

    Same rule as Claude Managed Agents, for the same reason: spend already incurred was never
    measured against a limit, so attaching one later would either have to ignore it (making the
    limit a lie) or charge it retroactively (stopping a session that never agreed to a cap).
    """

    status = 400
    reason = "budget_not_attachable"


class EnvironmentInUseError(ManagedAgentsError):
    status = 409
    reason = "environment_in_use"


class InvalidEnvironmentError(ManagedAgentsError):
    """The declaration is malformed -- an unknown field, a value out of range, a script too big."""

    status = 400
    reason = "invalid_environment"


class ImageNotAllowedError(ManagedAgentsError):
    """The environment named an image this deployment has not registered.

    Refused rather than ignored, and refused at write time: an environment that could name any
    image ref is an environment that runs arbitrary containers on the host's Docker daemon.
    """

    status = 400
    reason = "image_not_allowed"


class EgressHostNotAllowedError(ManagedAgentsError):
    """An environment declared an egress host outside the deployment-wide allowlist.

    See `docs/staffos/managed-agents-comparison.md` §5.6: the global list is the only real
    enforcement point, so a declaration that exceeds it could never be honoured and is refused
    at write time rather than silently narrowed.
    """

    status = 400
    reason = "egress_host_not_allowed"


class InvalidTokenError(ManagedAgentsError):
    """The presented bearer token is missing, unknown, revoked or expired.

    One error for all four, with one message. Telling an unauthenticated caller *which* of those
    it hit turns the endpoint into an oracle for which guesses name real tokens. Which one it
    was is on the row, for whoever is investigating.
    """

    status = 401
    reason = "invalid_token"
    headers = {"WWW-Authenticate": 'Bearer realm="managed-agents"'}


class TokenNotFoundError(ManagedAgentsError):
    status = 404
    reason = "token_not_found"


class RateLimitedError(ManagedAgentsError):
    """The tenant is sending faster than its allowance.

    Carries ``retry_after`` seconds in the header clients already know how to obey -- a 429
    without one invites an immediate retry, which is the behaviour the limit exists to prevent.
    """

    status = 429
    reason = "rate_limited"

    def __init__(self, message: str, *, retry_after: int = 1) -> None:
        super().__init__(message)
        self.retry_after = max(1, retry_after)
        self.headers = {"Retry-After": str(self.retry_after)}


class TriggerNotFoundError(ManagedAgentsError):
    status = 404
    reason = "trigger_not_found"


class InvalidTriggerError(ManagedAgentsError):
    """The schedule cannot be read, or the trigger has nothing to send.

    Refused at write time by computing the next occurrence from it: a cron expression that only
    fails when the poller reads it fails at three in the morning, in a log, to nobody.
    """

    status = 400
    reason = "invalid_trigger"


class WebhookNotFoundError(ManagedAgentsError):
    status = 404
    reason = "webhook_not_found"


class InvalidWebhookError(ManagedAgentsError):
    """The endpoint or its event subscription is not something this surface can deliver to."""

    status = 400
    reason = "invalid_webhook"


__all__ = [
    "AgentNotFoundError",
    "BudgetNotAttachableError",
    "EgressHostNotAllowedError",
    "EnvironmentInUseError",
    "EnvironmentNotFoundError",
    "EventTypeNotAcceptedError",
    "ImageNotAllowedError",
    "InvalidBudgetError",
    "InvalidEnvironmentError",
    "InvalidEventError",
    "InvalidTokenError",
    "InvalidTriggerError",
    "InvalidWebhookError",
    "ManagedAgentsError",
    "RateLimitedError",
    "SessionBudgetReachedError",
    "SessionBusyError",
    "SessionNotFoundError",
    "SessionTerminatedError",
    "TokenNotFoundError",
    "TriggerNotFoundError",
    "WebhookNotFoundError",
]
