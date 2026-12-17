import re
from typing import Annotated, Any
from urllib.parse import urlsplit

from pydantic import AliasChoices, BeforeValidator, Field, NonNegativeInt, PositiveInt, field_validator, model_validator
from pydantic_settings import BaseSettings


def _blank_as_unset(value: Any) -> Any:
    """Read an empty environment variable as "not set".

    A tri-state switch is written with no value in the deployment templates -- that empty line
    IS how "follow STAFFOS_ENTERPRISE_MODE" is expressed, and env_file hands it to the container
    as the empty string rather than leaving the variable out. A field default only applies when
    the variable is absent altogether, so pydantic would otherwise try to parse "" as a boolean
    and abort startup before the app is imported.
    """
    if isinstance(value, str) and not value.strip():
        return None
    return value


ModeFollowingBool = Annotated[bool | None, BeforeValidator(_blank_as_unset)]
"""An on/off setting that falls back to STAFFOS_ENTERPRISE_MODE while it is unset or empty."""


def _blank_as_false(value: Any) -> Any:
    """Read an empty environment variable as off.

    Same shape of problem as ``_blank_as_unset``, different answer. A switch that has to be
    written down explicitly has nothing to fall back to, so an empty line means off -- and
    without this, pydantic would try to parse "" as a boolean and abort startup, turning a
    stray blank in someone's .env into a container that will not boot.
    """
    if isinstance(value, str) and not value.strip():
        return False
    return value


OptInBool = Annotated[bool, BeforeValidator(_blank_as_false)]
"""An on/off setting that is off until written down, and reads an empty value as off."""


class StaffOSEnterpriseModeConfig(BaseSettings):
    """
    The single switch that makes this an enterprise deployment.

    Every StaffOS customisation is opt-in, so that an unconfigured deployment behaves exactly
    like upstream and upstream's test suite is unaffected. Making each of them its own variable
    made that true one item at a time, and turned "deploy the enterprise edition" into a list of
    variables that always move together.

    So there is one. Turning it on gives every StaffOS on/off setting its enterprise value; each
    of those keeps its own variable for the deployment that wants one of them the other way, and
    an explicit value always wins over what the mode implies.

    Settings that carry a VALUE rather than a state -- the application title, the logo URLs, the
    SSO client credentials -- cannot be implied by a switch and still have to be given.

    The unprefixed `ENTERPRISE_MODE` is accepted as well, so the same line in `.env` drives both
    this service and the web container, which reads that name.
    """

    STAFFOS_ENTERPRISE_MODE: bool = Field(
        description="Turn on the StaffOS enterprise deployment: branding from the environment "
        "and the extension layer, unless individually overridden.",
        default=False,
        validation_alias=AliasChoices("STAFFOS_ENTERPRISE_MODE", "ENTERPRISE_MODE"),
    )


class StaffOSAccountConfig(BaseSettings):
    """
    Who is allowed to become an account on this deployment.

    Upstream answers that with one flag, ALLOW_REGISTER, read by two paths that are only the
    same question on a public deployment: self-service email registration, and provisioning an
    account for an identity an OAuth provider has just authenticated. For GitHub or Google that
    conflation holds -- the provider proves nothing about the person's relationship to the
    deployment. For an enterprise gateway it does not: it has already established the person is
    staff, and refusing them an account because strangers may not sign themselves up is the
    wrong answer to the wrong question.

    So the two are separated here. Gateway provisioning is handled in
    ``staffos.portal_access.provisioning``; this switch governs the other half, and closes self-service
    registration outright on an enterprise deployment rather than leaving it riding on whatever
    ALLOW_REGISTER happens to be set to.
    """

    STAFFOS_SELF_SERVICE_REGISTER_ENABLED: ModeFollowingBool = Field(
        description="Allow anyone who can reach the console to register themselves an account "
        "through /console/api/email-register/*. Unset follows STAFFOS_ENTERPRISE_MODE, "
        "inverted: an enterprise deployment provisions accounts through the gateway, not "
        "through a public sign-up form.",
        default=None,
    )

    @model_validator(mode="after")
    def _resolve_self_service_register_enabled(self):
        """Fill the unset switch from the mode. See StaffOSEnterpriseModeConfig for why."""
        if self.STAFFOS_SELF_SERVICE_REGISTER_ENABLED is None:
            self.STAFFOS_SELF_SERVICE_REGISTER_ENABLED = not bool(getattr(self, "STAFFOS_ENTERPRISE_MODE", False))
        return self


class StaffOSBrandingConfig(BaseSettings):
    """
    Configuration for StaffOS branding.

    Upstream already ships a complete branding override layer in the frontend: every console
    and webapp surface renders `systemFeatures.branding.*` when `branding.enabled` is true and
    falls back to the Dify logo otherwise. Upstream only fills that payload for the ENTERPRISE
    edition, where it is fetched from the closed-source enterprise service.

    These settings let a COMMUNITY deployment fill the same payload from the environment, so the
    frontend needs no modification at all. Do NOT switch DEPLOYMENT_EDITION to ENTERPRISE just to
    obtain branding: that also activates remote enterprise service calls, enforced SSO and other
    behaviours that are unrelated to branding.
    """

    STAFFOS_BRANDING_ENABLED: ModeFollowingBool = Field(
        description="Fill SystemFeatures.branding from the environment so the frontend renders "
        "the enterprise identity instead of the Dify one. Unset follows STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    @model_validator(mode="after")
    def _resolve_branding_enabled(self):
        """Fill the unset switch from the mode. See StaffOSEnterpriseModeConfig for why."""
        if self.STAFFOS_BRANDING_ENABLED is None:
            self.STAFFOS_BRANDING_ENABLED = bool(getattr(self, "STAFFOS_ENTERPRISE_MODE", False))
        return self

    STAFFOS_BRANDING_APPLICATION_TITLE: str = Field(
        description="Application name shown in the console header, the document title and webapp surfaces.",
        default="",
    )

    STAFFOS_BRANDING_WORKSPACE_LOGO: str = Field(
        description="URL of the logo shown in the console navigation. Absolute URL, or a path served "
        "by the web container such as /logo/logo.svg.",
        default="",
    )

    STAFFOS_BRANDING_LOGIN_PAGE_LOGO: str = Field(
        description="URL of the logo shown on the sign-in page.",
        default="",
    )

    STAFFOS_BRANDING_FAVICON: str = Field(
        description="URL of the favicon.",
        default="",
    )


class StaffOSExtensionConfig(BaseSettings):
    """
    Configuration for the StaffOS extension layer.

    The extension layer is the single entry point through which enterprise code reaches the
    application: `extensions/ext_staffos.py` registers the enterprise blueprint and wires up
    hooks. It is disabled by default so that an unconfigured deployment behaves exactly like
    upstream, which also keeps upstream's test suite unaffected.
    """

    STAFFOS_EXTENSION_ENABLED: ModeFollowingBool = Field(
        description="Load the StaffOS extension layer: enterprise blueprint and hook "
        "registrations. Unset follows STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )
    STAFFOS_DB_NAMESPACE: str = Field(
        default="staffos",
        pattern=r"^[a-z][a-z0-9]{0,23}$",
        description="Prefix of StaffOS database identifiers. Set to the existing prefix before upgrading a database.",
    )
    STAFFOS_LEGACY_MIGRATION_PACKAGE_FORMAT: str = Field(
        default="",
        description="Additional exact manifest format accepted when importing existing resource migration packages.",
    )

    @model_validator(mode="after")
    def _resolve_extension_enabled(self):
        """Fill the unset switch from the mode. See StaffOSEnterpriseModeConfig for why."""
        if self.STAFFOS_EXTENSION_ENABLED is None:
            self.STAFFOS_EXTENSION_ENABLED = bool(getattr(self, "STAFFOS_ENTERPRISE_MODE", False))
        return self

    STAFFOS_API_URL_PREFIX: str = Field(
        description="URL prefix of the enterprise blueprint. Must not collide with any upstream "
        "blueprint prefix (/console/api, /api, /v1, /inner/api, /files, /mcp, /triggers).",
        default="/staffos/api",
    )

    STAFFOS_MANAGED_AGENTS_ENABLED: ModeFollowingBool = Field(
        description="Serve the Managed Agents surface (sessions, environments, event history) "
        "under the enterprise blueprint. Unset follows STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    @model_validator(mode="after")
    def _resolve_managed_agents_enabled(self):
        """Fill the unset switch from the mode. See StaffOSEnterpriseModeConfig for why.

        Kept separate from STAFFOS_EXTENSION_ENABLED even though the endpoints are served by the
        enterprise blueprint: a deployment can want the enterprise console without standing up a
        session runtime, and the tables exist either way (see staffos/managed/models.py), so
        turning this off is a surface decision rather than a schema one.
        """
        if self.STAFFOS_MANAGED_AGENTS_ENABLED is None:
            self.STAFFOS_MANAGED_AGENTS_ENABLED = bool(getattr(self, "STAFFOS_ENTERPRISE_MODE", False))
        return self

    STAFFOS_MANAGED_SESSION_EVENT_PAGE_SIZE: int = Field(
        description="Default number of events returned by one Managed Agents event listing.",
        default=100,
        ge=1,
        le=1000,
    )

    STAFFOS_MANAGED_TURN_QUEUE: str = Field(
        description="Celery queue that runs Managed Agents turns. Defaults to a queue the "
        "standard worker already consumes; point it at a dedicated queue to isolate long "
        "agent turns from workflow runs, and add that queue to CELERY_QUEUES.",
        default="workflow",
    )

    STAFFOS_MANAGED_TURN_LEASE_SECONDS: PositiveInt = Field(
        description="How long a claimed turn stays owned by its worker without a heartbeat. "
        "The worker renews while it runs; once this passes with no renewal the sweep treats "
        "the worker as dead. Must be comfortably longer than the renewal interval.",
        default=300,
    )

    STAFFOS_MANAGED_TURN_MAX_ATTEMPTS: PositiveInt = Field(
        description="How many times one turn may be handed to a worker before it is given up "
        "on. Counts crashed workers, not agent-level failures: a turn whose run reported an "
        "error is finished, not retried.",
        default=3,
    )

    STAFFOS_MANAGED_TURN_SWEEP_INTERVAL_MINUTES: PositiveInt = Field(
        description="How often to look for turns whose worker died. Sets the worst-case delay "
        "before a session stuck in running is recovered.",
        default=5,
    )

    STAFFOS_MANAGED_TRIGGER_POLL_INTERVAL_MINUTES: PositiveInt = Field(
        description="How often to look for cron triggers that have come due. Also the worst-case "
        "lateness of a firing, so a trigger written as 'every hour at :00' can start at :00 or "
        "at :00 plus this. Minute-level schedules need this at 1.",
        default=1,
    )

    STAFFOS_MANAGED_WEBHOOK_TIMEOUT_SECONDS: PositiveInt = Field(
        description="How long one webhook delivery may take before it counts as failed. Short on "
        "purpose: a receiver that needs longer than this should acknowledge and work "
        "asynchronously, because the alternative is a worker held open by somebody else's "
        "database.",
        default=10,
    )

    STAFFOS_MANAGED_WEBHOOK_MAX_RETRIES: int = Field(
        description="How many times to re-send a failed webhook delivery, with exponential "
        "backoff and jitter. 0 sends once and gives up. Retrying is safe here in a way retrying "
        "a turn is not: the payload carries the session id and the event cursor, so a duplicate "
        "is one the receiver can recognise.",
        default=5,
        ge=0,
        le=20,
    )

    STAFFOS_MANAGED_PUBLIC_API_ENABLED: ModeFollowingBool = Field(
        description="Serve the token-authenticated public Managed Agents API under "
        "<STAFFOS_API_URL_PREFIX>/v1. Separate from STAFFOS_MANAGED_AGENTS_ENABLED because the "
        "console surface answers to a signed-in operator while this one answers to anybody "
        "holding a token, and a deployment may reasonably want the first without the second. "
        "Unset follows STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    @model_validator(mode="after")
    def _resolve_public_api_enabled(self):
        """Fill the unset switch from the mode. See StaffOSEnterpriseModeConfig for why."""
        if self.STAFFOS_MANAGED_PUBLIC_API_ENABLED is None:
            self.STAFFOS_MANAGED_PUBLIC_API_ENABLED = bool(getattr(self, "STAFFOS_ENTERPRISE_MODE", False))
        return self

    STAFFOS_MANAGED_API_RATE_LIMIT_WRITE: int = Field(
        description="Requests per minute per tenant on public endpoints that create or change "
        "something. Taken from Anthropic's published Managed Agents figure rather than guessed: "
        "a session-per-request workload at that rate is already generous, and the number is one "
        "an integration written against that product will not trip over. 0 disables the limit.",
        default=300,
        ge=0,
    )

    STAFFOS_MANAGED_API_RATE_LIMIT_READ: int = Field(
        description="Requests per minute per tenant on public read endpoints. Four times the "
        "write allowance, for the same reason that product uses a higher one: polling an event "
        "cursor is the normal way to follow a session, and a limit that punished it would push "
        "callers onto the stream even where a poll is the right tool. 0 disables the limit.",
        default=1200,
        ge=0,
    )

    STAFFOS_SANDBOX_IMAGE_ALLOWLIST: str = Field(
        description="Container images an Environment may name, comma-separated. Operations "
        "registers these; a tenant chooses among them and cannot bring its own. Empty means no "
        "image has been registered, so an Environment that names one is refused -- it still "
        "runs on the deployment's default sandbox image when it names none.",
        default="",
    )

    STAFFOS_SANDBOX_EGRESS_ALLOWED_HOSTS: str = Field(
        description="Hosts the sandbox egress proxy will let out, comma-separated, in Squid "
        "dstdomain syntax (a leading dot covers subdomains). This is the deployment-wide set "
        "and the only enforcement point; an Environment's networking.allowed_hosts must be a "
        "subset of it. Must match what the agent_ssrf_proxy container is given, which is where "
        "it is actually enforced. Empty means egress is unrestricted, which is the shipped "
        "default.",
        default="",
    )


class StaffOSGovernanceConfig(BaseSettings):
    """
    The defaults an enterprise deployment needs for who may change what the platform runs, and
    who may use what it publishes.

    Upstream's defaults are written for a team that trusts every member: any member may install a
    plugin into the workspace. On this deployment every portal user joins as an editor, so the
    same default means anyone who can sign in can hand the plugin daemon a package to execute.
    Likewise a published web app is open to anyone holding its link.

    These follow STAFFOS_ENTERPRISE_MODE like the rest. The plugin default takes nothing out of
    anybody's view -- a member who used to see an install button sees it gone, and an admin can
    hand it back from the plugin settings. The web app gate does close links that used to be open,
    but only where portal-access -- itself never implied -- has already been switched on, and an
    App's owners can open theirs again in one click. The audit log and the invocation log only
    write down and read back what happens, and the telemetry export sends nothing anywhere until
    an operator names a collector.
    """

    STAFFOS_PLUGIN_PERMISSION_HARDENED: ModeFollowingBool = Field(
        description="Give a workspace that never chose its plugin permissions the enterprise "
        "default -- installs by owners and admins, remote debugging by nobody -- instead of "
        "upstream's 'everyone'. A choice an admin has saved is never overwritten. Unset follows "
        "STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED: ModeFollowingBool = Field(
        description="Hold published web apps to the portal: an App's owners choose between anyone "
        "with the link, anyone signed in to the portal (the default for an App nobody has set) and "
        "named people and organizations. Takes effect only with STAFFOS_PLATFORM_ENABLED, which "
        "is where the identity comes from. Unset follows STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    STAFFOS_AUDIT_LOG_ENABLED: ModeFollowingBool = Field(
        description="Record who changed what in the console, every sign-in and sign-out, and every "
        "web app visit turned away, in an append-only table the workspace administrators can search "
        "and export. Unset follows STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    STAFFOS_AUDIT_LOG_RETENTION_DAYS: int = Field(
        description="Days an audit record is kept before the daily purge removes it. 0 keeps every "
        "record; anything else must be at least 180, the six months the Cybersecurity Law asks "
        "network logs to be kept.",
        default=180,
    )

    @field_validator("STAFFOS_AUDIT_LOG_RETENTION_DAYS")
    @classmethod
    def _retention_meets_the_floor(cls, value: int) -> int:
        if value != 0 and value < 180:
            raise ValueError("STAFFOS_AUDIT_LOG_RETENTION_DAYS must be 0 (keep everything) or at least 180")
        return value

    STAFFOS_INVOCATION_LOG_ENABLED: ModeFollowingBool = Field(
        description="A workspace-wide log of every run of every app -- web app, API, explore, debug, "
        "triggers and managed agents -- with who ran it, how it ended, how long it took and how many "
        "tokens it used, for the workspace administrators. Read off upstream's own run records; the "
        "only thing it adds is which portal user each web app visitor was. Unset follows "
        "STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    STAFFOS_TELEMETRY_EXPORT_ENABLED: ModeFollowingBool = Field(
        description="Push upstream's enterprise telemetry -- traces, metrics and logs of every run -- "
        "to the OTLP collector in ENTERPRISE_OTLP_ENDPOINT, which upstream only allows in its "
        "Enterprise edition. Does nothing while that endpoint is empty. Content stays out unless "
        "ENTERPRISE_INCLUDE_CONTENT says otherwise. Unset follows STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    STAFFOS_AGENT_TRACE_ENABLED: ModeFollowingBool = Field(
        description="Keep every Agent run's execution trace -- each model request and tool call, "
        "with timing and tokens -- in this deployment's own database, viewable from the agent "
        "logs and the invocation log, whether or not the app sends traces to an external "
        "provider. Rides on upstream's collector, so it needs OPS_AGENT_TRACE_ENABLED on the api "
        "and DIFY_AGENT_APPLICATION_TRACING_ENABLED on the agent backend. Unset follows "
        "STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    STAFFOS_AGENT_TRACE_CAPTURE_CONTENT: OptInBool = Field(
        description="Keep prompts, model replies, tool arguments and tool results in the local "
        "traces of apps with no external provider, on every run. Off by default: without it a "
        "trace still shows the steps, their timing and tokens, and an app's editors can open a "
        "time-limited content window for the app they are debugging. Apps that send traces to an "
        "external provider keep that provider's own content setting.",
        default=False,
    )

    STAFFOS_AGENT_TRACE_RETENTION_DAYS: int = Field(
        description="Days a local Agent trace is kept before the daily purge removes it. 0 keeps every trace.",
        default=180,
        ge=0,
    )

    STAFFOS_AGENT_TRACE_CONTENT_RETENTION_DAYS: int = Field(
        description="Days the content of a local Agent trace -- prompts, replies, tool arguments "
        "and results, error messages -- is kept; after that the trace keeps its steps and timing "
        "only. 0 keeps content as long as the trace.",
        default=30,
        ge=0,
    )

    @model_validator(mode="after")
    def _resolve_mode_following(self):
        """Fill the unset switches from the mode. See StaffOSEnterpriseModeConfig for why."""
        mode = bool(getattr(self, "STAFFOS_ENTERPRISE_MODE", False))
        if self.STAFFOS_AGENT_TRACE_ENABLED is None:
            self.STAFFOS_AGENT_TRACE_ENABLED = mode
        if self.STAFFOS_PLUGIN_PERMISSION_HARDENED is None:
            self.STAFFOS_PLUGIN_PERMISSION_HARDENED = mode
        if self.STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED is None:
            self.STAFFOS_WEBAPP_ACCESS_CONTROL_ENABLED = mode
        if self.STAFFOS_AUDIT_LOG_ENABLED is None:
            self.STAFFOS_AUDIT_LOG_ENABLED = mode
        if self.STAFFOS_INVOCATION_LOG_ENABLED is None:
            self.STAFFOS_INVOCATION_LOG_ENABLED = mode
        if self.STAFFOS_TELEMETRY_EXPORT_ENABLED is None:
            self.STAFFOS_TELEMETRY_EXPORT_ENABLED = mode
        return self


class StaffOSDataScopingConfig(BaseSettings):
    """
    Whether members see only their own apps and agents.

    This is the one StaffOS switch that does NOT follow STAFFOS_ENTERPRISE_MODE, and the
    exception is deliberate. Every other customisation changes how the product looks or where it
    authenticates; this one changes who can see what. Turning it on by implication would mean an
    upgrade that flips the mode makes half a workspace's work vanish from its own lists -- which
    reads as data loss, not as a policy taking effect, and is exactly the report nobody can
    debug from the symptom.

    So it is off until someone writes the variable down, and an enterprise deployment that wants
    it says so in one more line. See docs/staffos/data-scoping.md for what it narrows and what
    it deliberately leaves shared.
    """

    STAFFOS_DATA_SCOPING_ENABLED: OptInBool = Field(
        description="Narrow app and agent visibility to what each member owns. Workspace owners "
        "and admins are never narrowed. Off unless set explicitly -- STAFFOS_ENTERPRISE_MODE "
        "does not imply it.",
        default=False,
    )


DEFAULT_STAFFOS_GATEWAY_URL = "http://platform-gateway:20000"
DEFAULT_STAFFOS_PRODUCT_KEY = "agentstudio"
DEFAULT_STAFFOS_SESSION_COOKIE_NAME = "STAFFOS_SID"
DEFAULT_STAFFOS_PORTAL_LOGIN_URL = "/auth/login"
DEFAULT_STAFFOS_FRONTEND_URI = "http://nginx:80"
DEFAULT_STAFFOS_PRODUCT_NAME = "智能体平台"
DEFAULT_STAFFOS_PRODUCT_VERSION = "1.0.0"
DEFAULT_STAFFOS_NACOS_SERVER_ADDR = "nacos:8848"
DEFAULT_STAFFOS_NACOS_SERVICE_NAME = "agentstudio-api"

_STAFFOS_PRODUCT_KEY_RE = re.compile(r"^[a-z][a-z0-9_-]{1,31}$")
_STAFFOS_SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+([+-][0-9A-Za-z.-]+)?$")
_STAFFOS_COOKIE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_STAFFOS_UPSTREAM_URI_RE = re.compile(r"^(lb://[a-zA-Z0-9._-]+(/.*)?|https?://[^\s]+)$")


class StaffOSPlatformConfig(BaseSettings):
    """StaffOS Platform 会话、资源目录、服务发现与技能市场配置。"""

    STAFFOS_SKILL_MARKET_ENABLED: OptInBool = Field(
        description="Install workspace skills from a SkillHub registry, as the signed-in person. "
        "Needs STAFFOS_PLATFORM_ENABLED and a SkillHub the gateway routes to. Off unless set "
        "explicitly -- STAFFOS_ENTERPRISE_MODE does not imply it, since not every deployment has one.",
        default=False,
    )

    STAFFOS_SKILL_MARKET_URL: str = Field(
        description="Base URL of SkillHub as the API server reaches it, with the person's gateway "
        "session attached. Blank means SkillHub behind the StaffOS Platform gateway, at "
        "STAFFOS_PLATFORM_GATEWAY_URL + /skillhub.",
        default="",
    )

    @field_validator("STAFFOS_SKILL_MARKET_URL", mode="before")
    @classmethod
    def _normalise_skill_market_url(cls, value: Any) -> Any:
        """Blank stays blank (behind the gateway); anything else must be an http(s) URL."""
        if value is None or (isinstance(value, str) and not value.strip()):
            return ""
        if not isinstance(value, str):
            return value
        url = value.strip().rstrip("/")
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError(
                "STAFFOS_SKILL_MARKET_URL must be an http(s) URL such as http://gateway.example.cn/skillhub"
            )
        return url

    STAFFOS_PLATFORM_ENABLED: OptInBool = Field(
        description="Sign in with StaffOS Platform gateway session (STAFFOS_SID + /auth/me), "
        "synchronize workspace roles and resource grants with StaffOS IAM, and expose the StaffOS "
        "product manifest endpoint. "
        "requires RBAC_ENABLED=false.",
        default=False,
    )

    STAFFOS_PLATFORM_GATEWAY_URL: str = Field(
        description="Base URL of StaffOS platform-gateway as the API server reaches it (server to "
        "server, e.g. http://platform-gateway:20000). Never derived from the request Host header.",
        default=DEFAULT_STAFFOS_GATEWAY_URL,
    )

    STAFFOS_PLATFORM_PRODUCT_KEY: str = Field(
        description="Product key declared in StaffOS product-manifest.yaml (lowercase, 2-32 chars).",
        default=DEFAULT_STAFFOS_PRODUCT_KEY,
    )

    STAFFOS_PLATFORM_TENANT_ID: NonNegativeInt | None = Field(
        description="Optional StaffOS IAM tenant required for console and WebApp portal sessions.",
        default=None,
    )

    STAFFOS_PLATFORM_PRODUCT_NAME: str = Field(
        description="Display name declared in StaffOS product-manifest.yaml.",
        default=DEFAULT_STAFFOS_PRODUCT_NAME,
    )

    STAFFOS_PLATFORM_PRODUCT_VERSION: str = Field(
        description="Semver version declared in StaffOS product-manifest.yaml.",
        default=DEFAULT_STAFFOS_PRODUCT_VERSION,
    )

    STAFFOS_PLATFORM_SESSION_COOKIE_NAME: str = Field(
        description="Name of the StaffOS BFF session cookie issued by platform-gateway.",
        default=DEFAULT_STAFFOS_SESSION_COOKIE_NAME,
    )

    STAFFOS_PLATFORM_PORTAL_LOGIN_URL: str = Field(
        description="Browser-accessible StaffOS login URL. Supports same-origin relative paths "
        "(default /auth/login) or absolute http(s) URLs. Blank keeps the sign-in notice.",
        default=DEFAULT_STAFFOS_PORTAL_LOGIN_URL,
    )

    STAFFOS_PLATFORM_FRONTEND_URI: str = Field(
        description="Upstream frontend URI emitted in /.well-known/staffos-manifest.yaml "
        "(e.g. http://nginx:80 or lb://agentstudio-web).",
        default=DEFAULT_STAFFOS_FRONTEND_URI,
    )

    STAFFOS_PLATFORM_BACKEND_URI: str = Field(
        description="Upstream backend URI emitted in /.well-known/staffos-manifest.yaml. "
        "Blank defaults to lb://<NACOS_SERVICE_NAME> when Nacos is enabled, else http://api:5001.",
        default="",
    )

    STAFFOS_PLATFORM_NACOS_ENABLED: OptInBool = Field(
        description="Register this API instance with StaffOS Nacos on startup and keep its "
        "heartbeat alive so platform-iam discovers /.well-known/staffos-manifest.yaml automatically.",
        default=False,
    )

    STAFFOS_PLATFORM_NACOS_SERVER_ADDR: str = Field(
        description="Nacos server host:port (or http(s) URL), e.g. nacos:8848.",
        default=DEFAULT_STAFFOS_NACOS_SERVER_ADDR,
    )

    STAFFOS_PLATFORM_NACOS_NAMESPACE: str = Field(
        description="Nacos namespace ID. Blank uses the default public namespace.",
        default="",
    )

    STAFFOS_PLATFORM_NACOS_GROUP: str = Field(
        description="Nacos service group name.",
        default="DEFAULT_GROUP",
    )

    STAFFOS_PLATFORM_NACOS_USERNAME: str = Field(
        description="Nacos username when Nacos auth is enabled (StaffOS mandates auth).",
        default="nacos",
    )

    STAFFOS_PLATFORM_NACOS_PASSWORD: str = Field(
        description="Nacos password matching StaffOS platform deploy/.env NACOS_PASSWORD.",
        default="",
    )

    STAFFOS_PLATFORM_NACOS_SERVICE_NAME: str = Field(
        description="Service name registered in Nacos for backend lb:// routing and discovery.",
        default=DEFAULT_STAFFOS_NACOS_SERVICE_NAME,
    )

    STAFFOS_PLATFORM_NACOS_INSTANCE_IP: str = Field(
        description="IP or hostname registered in Nacos so platform-iam and platform-gateway can "
        "reach this API container. Blank auto-detects the container IP.",
        default="",
    )

    STAFFOS_PLATFORM_NACOS_INSTANCE_PORT: PositiveInt = Field(
        description="Port registered in Nacos for this API container.",
        default=5001,
    )

    @field_validator("STAFFOS_PLATFORM_GATEWAY_URL", mode="before")
    @classmethod
    def _normalise_staffos_gateway_url(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_STAFFOS_GATEWAY_URL
        if not isinstance(value, str):
            return value
        url = value.strip().rstrip("/")
        parsed = urlsplit(url)
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or parsed.query or parsed.fragment:
            raise ValueError(
                "STAFFOS_PLATFORM_GATEWAY_URL must be an http(s) base URL such as http://platform-gateway:20000"
            )
        return url

    @field_validator("STAFFOS_PLATFORM_PRODUCT_KEY", mode="before")
    @classmethod
    def _normalise_staffos_product_key(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_STAFFOS_PRODUCT_KEY
        if not isinstance(value, str):
            return value
        key = value.strip()
        if not _STAFFOS_PRODUCT_KEY_RE.fullmatch(key):
            raise ValueError("STAFFOS_PLATFORM_PRODUCT_KEY must match ^[a-z][a-z0-9_-]{1,31}$ (e.g. agentstudio)")
        return key

    @field_validator("STAFFOS_PLATFORM_PRODUCT_VERSION", mode="before")
    @classmethod
    def _normalise_staffos_product_version(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_STAFFOS_PRODUCT_VERSION
        if not isinstance(value, str):
            return value
        version = value.strip()
        if not _STAFFOS_SEMVER_RE.fullmatch(version):
            raise ValueError("STAFFOS_PLATFORM_PRODUCT_VERSION must be a semantic version such as 1.0.0")
        return version

    @field_validator("STAFFOS_PLATFORM_SESSION_COOKIE_NAME", mode="before")
    @classmethod
    def _normalise_staffos_cookie_name(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_STAFFOS_SESSION_COOKIE_NAME
        if not isinstance(value, str):
            return value
        name = value.strip()
        if not _STAFFOS_COOKIE_NAME_RE.fullmatch(name):
            raise ValueError("STAFFOS_PLATFORM_SESSION_COOKIE_NAME must be a valid HTTP cookie name")
        return name

    @field_validator("STAFFOS_PLATFORM_PORTAL_LOGIN_URL", mode="before")
    @classmethod
    def _normalise_staffos_portal_login_url(cls, value: Any) -> Any:
        """Accepts a same-origin relative path (e.g. /auth/login) or an absolute http(s) URL."""
        if value is None:
            return ""
        if not isinstance(value, str):
            return value
        url = value.strip()
        if not url:
            return ""
        if any(char.isspace() or ord(char) < 32 for char in url) or "\\" in url:
            raise ValueError("STAFFOS_PLATFORM_PORTAL_LOGIN_URL contains invalid characters")
        if url.startswith("/"):
            if url.startswith("//") or "://" in url:
                raise ValueError("STAFFOS_PLATFORM_PORTAL_LOGIN_URL relative path must not be protocol-relative")
            return url
        parsed = urlsplit(url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
        ):
            raise ValueError(
                "STAFFOS_PLATFORM_PORTAL_LOGIN_URL must be a relative path (/auth/login) or absolute http(s) URL"
            )
        _ = parsed.port
        return url

    @field_validator("STAFFOS_PLATFORM_FRONTEND_URI", mode="before")
    @classmethod
    def _normalise_staffos_frontend_uri(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return DEFAULT_STAFFOS_FRONTEND_URI
        if not isinstance(value, str):
            return value
        uri = value.strip().rstrip("/")
        if not _STAFFOS_UPSTREAM_URI_RE.fullmatch(uri):
            raise ValueError("STAFFOS_PLATFORM_FRONTEND_URI must be an http(s):// or lb:// URI")
        return uri

    @field_validator("STAFFOS_PLATFORM_BACKEND_URI", mode="before")
    @classmethod
    def _normalise_staffos_backend_uri(cls, value: Any) -> Any:
        if value is None or (isinstance(value, str) and not value.strip()):
            return ""
        if not isinstance(value, str):
            return value
        uri = value.strip().rstrip("/")
        if not _STAFFOS_UPSTREAM_URI_RE.fullmatch(uri):
            raise ValueError("STAFFOS_PLATFORM_BACKEND_URI must be blank or an http(s):// or lb:// URI")
        return uri


class StaffOSAgentQualityConfig(BaseSettings):
    """
    How an Agent's quality is checked and how far one run may go.

    Two capabilities, both following STAFFOS_ENTERPRISE_MODE, both described in
    docs/staffos/agent-quality.md:

    * Evaluation. Upstream ships a complete evaluation module (datasets, judges, Agent trajectory
      metrics, heartbeat recovery) but serves it only on the ENTERPRISE and CLOUD editions -- a
      product tier, not a dependency: every line of it is in this repository. On top of it the
      enterprise layer adds repeated runs (pass@k / pass^k), version comparison, deterministic
      process assertions and a case set fed from Agent logs.
    * Run limits. Upstream stops an Agent turn at 500 model requests, written into the runtime.
      An Agent can be given lower limits of its own, the deployment caps what any Agent may ask
      for, and a turn that keeps calling the same tool with the same arguments is warned and then
      stopped. The limits travel to the agent backend as one extra layer, so the agent backend must
      be the same enterprise build as this API.

    Neither takes anything away from anyone: evaluation adds a section, and limits only apply to an
    Agent somebody gave limits -- the loop guard aside, which stops nothing a healthy run does.
    """

    STAFFOS_EVALUATION_ENABLED: ModeFollowingBool = Field(
        description="Serve upstream's Evaluation on this edition, with the enterprise additions "
        "(repeated runs, version comparison, process assertions, case sets). Unset follows "
        "STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    STAFFOS_AGENT_LIMITS_ENABLED: ModeFollowingBool = Field(
        description="Apply per-Agent run limits and the repeated-tool-call guard to every Agent "
        "turn. Needs the enterprise agent backend, which knows the staffos_limits layer. Unset "
        "follows STAFFOS_ENTERPRISE_MODE.",
        default=None,
    )

    STAFFOS_AGENT_MAX_STEPS_CAP: PositiveInt = Field(
        description="The most model requests any Agent turn may be given. Values above the runtime's "
        "own 500 have no effect: an Agent can only be limited further, never loosened.",
        default=500,
    )

    STAFFOS_AGENT_MAX_TOOL_CALLS_CAP: int = Field(
        description="The most tool calls any Agent turn may be given. 0 sets no deployment cap.",
        default=0,
        ge=0,
    )

    STAFFOS_AGENT_MAX_DURATION_CAP_SECONDS: int = Field(
        description="The longest any Agent turn may be given, in seconds. 0 sets no deployment cap; "
        "the agent backend's own run timeout applies regardless.",
        default=0,
        ge=0,
    )

    STAFFOS_AGENT_LOOP_WARN_THRESHOLD: PositiveInt = Field(
        description="When one tool has been called this many times with identical arguments in one "
        "turn, the model is told so before its next request.",
        default=3,
    )

    STAFFOS_AGENT_LOOP_STOP_THRESHOLD: PositiveInt = Field(
        description="When one tool has been called this many times with identical arguments in one "
        "turn, the turn stops as loop_detected. Must be greater than the warning threshold.",
        default=6,
    )

    @model_validator(mode="after")
    def _resolve_agent_quality(self):
        """Fill the unset switches from the mode, and keep the loop thresholds in order."""
        mode = bool(getattr(self, "STAFFOS_ENTERPRISE_MODE", False))
        if self.STAFFOS_EVALUATION_ENABLED is None:
            self.STAFFOS_EVALUATION_ENABLED = mode
        if self.STAFFOS_AGENT_LIMITS_ENABLED is None:
            self.STAFFOS_AGENT_LIMITS_ENABLED = mode
        if self.STAFFOS_AGENT_LOOP_STOP_THRESHOLD <= self.STAFFOS_AGENT_LOOP_WARN_THRESHOLD:
            raise ValueError("STAFFOS_AGENT_LOOP_STOP_THRESHOLD must be greater than STAFFOS_AGENT_LOOP_WARN_THRESHOLD")
        return self
