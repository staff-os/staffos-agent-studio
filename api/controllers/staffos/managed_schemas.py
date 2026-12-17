"""Request shapes and response helpers shared by both Managed Agents surfaces.

The console controllers and the token-authenticated public API accept the same bodies and return
the same errors, and this is where that sameness lives. It deliberately imports no namespace and
no blueprint: each surface registers these models on its own namespace, so nothing here forces
the public API to import the console blueprint just to learn what a session payload looks like.

Keeping the payload models here rather than beside the console handlers is what makes "one
contract, two mounts" true rather than aspirational -- a field added for the console is a field
the public API accepts on the same request, because it is literally the same model.
"""

from flask import request
from pydantic import BaseModel, Field

from staffos.managed.errors import ManagedAgentsError

#: Bounds one listing. A caller that wants everything pages; without a ceiling one request can
#: ask for a session's entire history at once.
MAX_PAGE_SIZE = 200


class CreateSessionPayload(BaseModel):
    agent_id: str = Field(min_length=1)
    agent_config_version_id: str | None = None
    environment_id: str | None = None
    title: str | None = Field(default=None, max_length=255)
    metadata: dict | None = None
    budget: dict | None = None
    initial_events: list[dict] | None = Field(default=None, max_length=50)


class UpdateSessionPayload(BaseModel):
    title: str | None = Field(default=None, max_length=255)
    metadata: dict | None = None
    budget: dict | None = None
    clear_budget: bool = False


class SendEventsPayload(BaseModel):
    events: list[dict] = Field(min_length=1, max_length=50)


class CreateEnvironmentPayload(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    description: str | None = None
    config: dict | None = None
    metadata: dict | None = None


class UpdateEnvironmentPayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    description: str | None = None
    config: dict | None = None
    metadata: dict | None = None


class CreateTriggerPayload(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    agent_id: str = Field(min_length=1)
    #: Five fields, or one of cron's predefined expressions. Validated by computing the next
    #: occurrence from it -- see staffos/managed/trigger_service.py.
    cron_expression: str = Field(min_length=1, max_length=255)
    events: list[dict] = Field(min_length=1, max_length=50)
    timezone: str = Field(default="UTC", max_length=64)
    agent_config_version_id: str | None = None
    environment_id: str | None = None
    budget: dict | None = None
    metadata: dict | None = None
    enabled: bool = True


class UpdateTriggerPayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    cron_expression: str | None = Field(default=None, min_length=1, max_length=255)
    timezone: str | None = Field(default=None, max_length=64)
    events: list[dict] | None = Field(default=None, min_length=1, max_length=50)
    budget: dict | None = None
    metadata: dict | None = None
    enabled: bool | None = None


class CreateWebhookPayload(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    url: str = Field(min_length=1, max_length=2048)
    #: Omit for every deliverable type. A subscription to a type this surface never sends is
    #: refused rather than stored -- it would look like a filter and behave like a dead webhook.
    event_types: list[str] | None = None


class UpdateWebhookPayload(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=255)
    url: str | None = Field(default=None, min_length=1, max_length=2048)
    event_types: list[str] | None = None
    enabled: bool | None = None


def error_response(exc: ManagedAgentsError) -> tuple[dict, int] | tuple[dict, int, dict[str, str]]:
    """Translate a domain error into the wire shape clients branch on.

    ``reason`` is the stable part; ``message`` is for humans and may change. Errors that are only
    well-formed with a header -- a 401 without ``WWW-Authenticate``, a 429 without
    ``Retry-After`` -- carry it on themselves, so it arrives however the error was raised.
    """
    body = {"reason": exc.reason, "message": exc.message}
    return (body, exc.status, exc.headers) if exc.headers else (body, exc.status)


def int_arg(name: str, default: int) -> int:
    """Read a query parameter as an integer, falling back rather than failing.

    A malformed ``limit`` is a client that will read a page it did not expect, not a request
    worth refusing; the value is clamped by the caller either way.
    """
    raw = request.args.get(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except ValueError:
        return default


__all__ = [
    "MAX_PAGE_SIZE",
    "CreateEnvironmentPayload",
    "CreateSessionPayload",
    "CreateTriggerPayload",
    "CreateWebhookPayload",
    "SendEventsPayload",
    "UpdateEnvironmentPayload",
    "UpdateSessionPayload",
    "UpdateTriggerPayload",
    "UpdateWebhookPayload",
    "error_response",
    "int_arg",
]
