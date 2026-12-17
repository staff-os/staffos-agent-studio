"""What a portable Agent package leaves out that a migration puts back: tool credentials and secrets.

Upstream's portable package (``make_portable_agent_soul``) is written for strangers: every Dify tool
is set to ``unauthorized`` with no ``credential_ref``, and every secret keeps only its name. Imported
like that, an Agent in a fresh environment calls each plugin tool unauthorised and starts every CLI
tool without the keys it needs -- it imports, and then nothing works until somebody re-authorises
each tool and retypes each secret by hand.

A migration goes between environments of one deployment, so it carries what is needed to wire the
Agent back up:

* **which credential each tool used** -- an id, not a secret, so always. The import points the tool
  at the same credential's counterpart here (migrated in the same package, or matched to one that
  exists), and failing that at this workspace's default credential for the provider -- the one the
  runtime would pick anyway, now recorded so the composer shows the tool authorised and the plugin
  is invoked with the right credential type;
* **secret values** -- only when the package was exported with secrets, as everything else is.

Exported per Agent package, keyed by its ``package_ref`` in the DSL, under the resource's
``meta["agent_souls"]``. Applied in two passes (see ``importer``): what the package itself pins goes
in before an overwrite lays the target's own wiring over the result (the package wins where it has
a value), the default credential afterwards (the target's own choice wins over a default).
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .refs import CREDENTIALED_PROVIDERS, credential_of, tool_ref

#: ``(provider, source credential id or None) -> (credential id here, credential type)``. With a
#: source id it answers only with that credential's counterpart; with ``None``, the default.
CredentialLookup = Callable[[str, str | None], tuple[str, str] | None]

_NAME_KEYS = ("name", "key", "env_name", "variable")


def _name(item: Mapping[str, Any]) -> str | None:
    for key in _NAME_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return None


def _cli_key(tool: Mapping[str, Any]) -> str | None:
    for key in ("id", "name", "tool_name"):
        value = tool.get(key)
        if isinstance(value, str) and value:
            return value
    return None


def _secret_values(entries: Any) -> dict[str, str]:
    values: dict[str, str] = {}
    for item in entries or []:
        if isinstance(item, Mapping):
            name, value = _name(item), item.get("value")
            if name and isinstance(value, str) and value:
                values[name] = value
    return values


def _dify_tools(soul: Mapping[str, Any]) -> list[Any]:
    return list((soul.get("tools") or {}).get("dify_tools") or [])


def _cli_tools(soul: Mapping[str, Any]) -> list[Any]:
    return list((soul.get("tools") or {}).get("cli_tools") or [])


def soul_extras(soul: Mapping[str, Any], *, include_secrets: bool) -> dict[str, Any]:
    """What to carry next to the portable package of ``soul``; empty when there is nothing."""
    extras: dict[str, Any] = {}
    pinned = []
    for tool in _dify_tools(soul):
        if not isinstance(tool, Mapping):
            continue
        ref = tool_ref(tool)
        credential_id = credential_of(tool)
        if ref is not None and ref.provider_type in CREDENTIALED_PROVIDERS and credential_id:
            pinned.append(
                {"provider": ref.provider_id, "tool_name": tool.get("tool_name"), "credential_id": credential_id}
            )
    if pinned:
        extras["tool_credentials"] = pinned
    if include_secrets:
        env = _secret_values((soul.get("env") or {}).get("secret_refs"))
        if env:
            extras["env_secrets"] = env
        cli: dict[str, dict[str, str]] = {}
        for tool in _cli_tools(soul):
            if not isinstance(tool, Mapping):
                continue
            key, values = _cli_key(tool), _secret_values((tool.get("env") or {}).get("secret_refs"))
            if key and values:
                cli[key] = values
        if cli:
            extras["cli_secrets"] = cli
    return extras


@dataclass
class Wiring:
    """What was put back, so the import does not also warn that it is missing."""

    providers: set[str] = field(default_factory=set)
    secrets: set[str] = field(default_factory=set)

    def merge(self, other: Wiring) -> None:
        self.providers |= other.providers
        self.secrets |= other.secrets


def restore_secrets(soul: dict[str, Any], extras: Mapping[str, Any]) -> set[str]:
    """Fill the blank secret values of ``soul`` from the package; returns the names filled."""
    restored: set[str] = set()

    def fill(entries: Iterable[Any], values: Mapping[str, str]) -> None:
        for item in entries:
            if not isinstance(item, dict):
                continue
            name = _name(item)
            if name and name in values and not item.get("value"):
                item["value"] = values[name]
                restored.add(name)

    fill((soul.get("env") or {}).get("secret_refs") or [], extras.get("env_secrets") or {})
    cli_values = extras.get("cli_secrets") or {}
    for tool in _cli_tools(soul):
        if isinstance(tool, dict) and (key := _cli_key(tool)) in cli_values:
            fill((tool.get("env") or {}).get("secret_refs") or [], cli_values[key])
    return restored


def bind_tool_credentials(
    soul: dict[str, Any], extras: Mapping[str, Any], lookup: CredentialLookup, *, pinned_only: bool
) -> set[str]:
    """Point every unauthorised builtin / plugin tool of ``soul`` at a credential here.

    ``pinned_only`` binds only tools whose source credential has a counterpart here; otherwise a
    tool with none gets this workspace's default credential for its provider, when there is one.
    Returns the provider names bound, in the forms upstream's import warnings name them.
    """
    pinned: dict[tuple[str, Any], str] = {}
    by_provider: dict[str, str] = {}
    for entry in extras.get("tool_credentials") or []:
        if isinstance(entry, Mapping) and entry.get("provider") and entry.get("credential_id"):
            pinned[(str(entry["provider"]), entry.get("tool_name"))] = str(entry["credential_id"])
            by_provider.setdefault(str(entry["provider"]), str(entry["credential_id"]))
    bound: set[str] = set()
    for tool in _dify_tools(soul):
        if not isinstance(tool, dict):
            continue
        ref = tool_ref(tool)
        if ref is None or ref.provider_type not in CREDENTIALED_PROVIDERS:
            continue
        if credential_of(tool) and tool.get("credential_type") != "unauthorized":
            continue
        source_id = pinned.get((ref.provider_id, tool.get("tool_name"))) or by_provider.get(ref.provider_id)
        target = lookup(ref.provider_id, source_id) if source_id else None
        if target is None and not pinned_only:
            target = lookup(ref.provider_id, None)
        if target is None:
            continue
        credential_id, credential_type = target
        tool["credential_ref"] = {"type": "provider", "id": credential_id, "provider": ref.provider_id}
        tool["credential_type"] = credential_type
        bound.add(ref.provider_id)
        if isinstance(tool.get("provider"), str) and tool["provider"]:
            bound.add(tool["provider"])
    return bound


#: Tools authorised by their provider rather than by a credential of their own: an API tool by
#: the key stored with it, an MCP server by its headers or OAuth, a workflow tool by nothing at
#: all. Each provider is migrated as a resource of its own (an MCP server that wants OAuth says
#: so when it is imported), so there is no per-tool authorisation left for anyone to do.
PROVIDER_AUTHORISED = frozenset({"api", "mcp", "workflow"})


def provider_authorised(soul: dict[str, Any]) -> set[str]:
    """Provider names of the tools in ``soul`` whose authorisation lives with the provider.

    In the forms upstream's import warnings name them (``provider`` or ``provider_id``): upstream
    warns that every tool of an imported Agent requires authorisation, these included.
    """
    names: set[str] = set()
    for tool in _dify_tools(soul):
        if not isinstance(tool, dict) or tool.get("provider_type") not in PROVIDER_AUTHORISED:
            continue
        names.update(tool[key] for key in ("provider", "provider_id") if isinstance(tool.get(key), str) and tool[key])
    return names


def package_souls(data: Mapping[str, Any]) -> Iterable[tuple[str, dict[str, Any]]]:
    """``(package_ref, soul)`` of every Agent package in an app DSL, as mutable dicts."""
    for package_ref, package in (data.get("agent_packages") or {}).items():
        soul = package.get("soul") if isinstance(package, dict) else None
        if isinstance(soul, dict):
            yield str(package_ref), soul


def package_refs_by_node(data: Mapping[str, Any]) -> dict[str, str]:
    """Workflow node id -> the Agent package its node was exported as (``agent_binding.package_ref``)."""
    result: dict[str, str] = {}
    graph = ((data.get("workflow") or {}).get("graph") or {}) if isinstance(data.get("workflow"), Mapping) else {}
    for node in graph.get("nodes") or []:
        if not isinstance(node, Mapping):
            continue
        binding = (node.get("data") or {}).get("agent_binding") if isinstance(node.get("data"), Mapping) else None
        if isinstance(binding, Mapping) and binding.get("package_ref") and node.get("id"):
            result[str(node["id"])] = str(binding["package_ref"])
    return result
