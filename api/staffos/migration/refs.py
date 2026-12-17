"""Finding and rewriting cross-resource references inside configuration documents.

A workflow graph, an Agent App's model config and an Agent Soul each name the tools and knowledge
bases they use, in a handful of shapes. Tool references come in two:

* ``provider_type`` + ``provider_id`` -- tool nodes, ``agent_mode.tools`` entries and Agent Soul
  ``dify_tools`` (which may name a plugin tool by ``plugin_id`` + ``provider`` instead);
* ``type`` + ``provider_name`` -- the tool list of an Agent (strategy) node, where ``provider_name``
  holds what the others call ``provider_id`` (``core/workflow/nodes/agent/runtime_support.py``).

``tool_ref`` reads both, so one walk over the whole document finds every tool reference --
including ones in places this module was never told about, such as a tool inside an agent node
inside an iteration -- and reports which key holds the id, so a rewrite writes it back in place.

Builtin and plugin tools are named by plugin identifiers, which are the same in every environment,
but the credential a reference pins (``credential_id``, or ``credential_ref.id`` on a Soul tool) is
a row of the source workspace. Those are collected per provider and rewritten like any other id.

Models are named by provider and model name, the same in every environment, but they run with the
credential the workspace has configured for that provider or that custom model -- which a brand-new
environment does not have. ``model_refs`` reads the selector shapes (LLM selectors with ``mode`` /
``completion_params``, ``model_type``-tagged selectors of Agent (strategy) nodes, rerank selectors,
an Agent Soul's ``model``) so the export can carry those credentials too.

Knowledge-base references have no common shape, so they are matched on the three forms that
exist: ``dataset_ids`` lists on knowledge-retrieval nodes, ``{"dataset": {"id": ...}}`` in a chat
app's ``dataset_configs``, and ``{"id", "name"}`` entries under an Agent Soul's knowledge sets.

Every function here works on plain dicts and lists and never on ORM rows, so the same code runs over
a configuration read from the database (to work out what an export must include) and over a DSL
read from a package (to point it at what the target environment has).
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any

#: ``ToolProviderType`` values. Workflow, API and MCP ids name rows of one workspace; builtin and
#: plugin tools are named by plugin identifiers and reach the target as plugin dependencies.
WORKFLOW_PROVIDER = "workflow"
API_PROVIDER = "api"
MCP_PROVIDER = "mcp"
BUILTIN_PROVIDER = "builtin"
PLUGIN_PROVIDER = "plugin"
CREDENTIALED_PROVIDERS = frozenset({BUILTIN_PROVIDER, PLUGIN_PROVIDER})
_TOOL_TYPES = frozenset({WORKFLOW_PROVIDER, API_PROVIDER, MCP_PROVIDER, BUILTIN_PROVIDER, PLUGIN_PROVIDER})


@dataclass(frozen=True)
class ToolRef:
    provider_type: str
    provider_id: str
    #: The key ``provider_id`` lives under in the mapping, or ``""`` when it is assembled from
    #: ``plugin_id`` + ``provider`` and has no single key to rewrite.
    id_key: str

    @property
    def legacy(self) -> bool:
        """An Agent (strategy) node's tool, whose ``provider_name`` is the id rather than a name."""
        return self.id_key == "provider_name"


def tool_ref(node: Mapping[str, Any]) -> ToolRef | None:
    provider_type = node.get("provider_type")
    if isinstance(provider_type, str):
        provider_id = node.get("provider_id")
        if isinstance(provider_id, str) and provider_id:
            return ToolRef(provider_type, provider_id, "provider_id")
        plugin_id, provider = node.get("plugin_id"), node.get("provider")
        if (
            provider_type in CREDENTIALED_PROVIDERS
            and isinstance(plugin_id, str)
            and plugin_id
            and isinstance(provider, str)
            and provider
        ):
            return ToolRef(provider_type, f"{plugin_id}/{provider}", "")
        return None
    provider_name, tool_name = node.get("provider_name"), node.get("tool_name")
    if not (isinstance(provider_name, str) and provider_name and isinstance(tool_name, str)):
        return None
    kind = node.get("type")
    if kind in _TOOL_TYPES:
        return ToolRef(str(kind), provider_name, "provider_name")
    if kind is None and "tool_label" in node:
        # The runtime reads a missing ``type`` as builtin.
        return ToolRef(BUILTIN_PROVIDER, provider_name, "provider_name")
    return None


LLM_MODEL_TYPE = "llm"
RERANK_MODEL_TYPE = "rerank"


@dataclass(frozen=True)
class ModelRef:
    provider: str
    model: str
    model_type: str


def _text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip())


def model_refs(node: Mapping[str, Any]) -> Iterator[ModelRef]:
    """Every model ``node`` selects, in the shapes model selectors take."""
    provider = node.get("provider")
    if _text(provider):
        name, model, model_type = node.get("name"), node.get("model"), node.get("model_type")
        if _text(name) and ("mode" in node or "completion_params" in node):
            # LLM, question-classifier and parameter-extractor nodes; a chat app's model config.
            yield ModelRef(str(provider), str(name), LLM_MODEL_TYPE)
        elif _text(model) and _text(model_type):
            # Agent (strategy) node parameters and other model-selector values.
            yield ModelRef(str(provider), str(model), str(model_type))
    model_provider, model, plugin_id = node.get("model_provider"), node.get("model"), node.get("plugin_id")
    if _text(model_provider) and _text(model) and "plugin_id" in node:
        # An Agent Soul's model: the provider may be the short name next to its plugin id.
        full = str(model_provider)
        if "/" not in full and _text(plugin_id):
            full = f"{plugin_id}/{full}"
        yield ModelRef(full, str(model), LLM_MODEL_TYPE)
    rerank = node.get("reranking_model")
    if isinstance(rerank, Mapping):
        rerank_provider = rerank.get("provider") or rerank.get("reranking_provider_name")
        rerank_model = rerank.get("model") or rerank.get("reranking_model_name")
        if _text(rerank_provider) and _text(rerank_model):
            yield ModelRef(str(rerank_provider), str(rerank_model), RERANK_MODEL_TYPE)


def credential_of(node: Mapping[str, Any]) -> str | None:
    """The credential a tool reference pins, if it pins one."""
    credential_id = node.get("credential_id")
    if isinstance(credential_id, str) and credential_id:
        return credential_id
    ref = node.get("credential_ref")
    if isinstance(ref, Mapping) and isinstance(ref.get("id"), str) and ref["id"]:
        return str(ref["id"])
    return None


@dataclass
class References:
    workflow_tools: set[str] = field(default_factory=set)
    api_tools: set[str] = field(default_factory=set)
    #: MCP references (a server identifier, or a row id in older documents) -> display name.
    mcp_providers: dict[str, str] = field(default_factory=dict)
    #: Builtin / plugin provider -> the credential ids references pin; ``""`` stands for "whichever
    #: credential the runtime picks by default", which is what a reference without one gets.
    builtin_tools: dict[str, set[str]] = field(default_factory=dict)
    #: The models selected anywhere in the document; see ``model_refs``.
    models: set[ModelRef] = field(default_factory=set)
    datasets: dict[str, str] = field(default_factory=dict)

    def merge(self, other: References) -> None:
        self.workflow_tools |= other.workflow_tools
        self.api_tools |= other.api_tools
        for ref, name in other.mcp_providers.items():
            if name or ref not in self.mcp_providers:
                self.mcp_providers[ref] = name
        for provider, credential_ids in other.builtin_tools.items():
            self.builtin_tools.setdefault(provider, set()).update(credential_ids)
        self.models |= other.models
        for dataset_id, name in other.datasets.items():
            if name or dataset_id not in self.datasets:
                self.datasets[dataset_id] = name


def _walk(value: Any) -> Iterator[Mapping[str, Any]]:
    stack = [value]
    while stack:
        current = stack.pop()
        if isinstance(current, Mapping):
            yield current
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)


def tool_refs(document: Any) -> Iterator[tuple[Mapping[str, Any], ToolRef]]:
    for node in _walk(document):
        ref = tool_ref(node)
        if ref is not None:
            yield node, ref


def collect(document: Any) -> References:
    refs = References()
    for node in _walk(document):
        ref = tool_ref(node)
        if ref is not None:
            if ref.provider_type == WORKFLOW_PROVIDER:
                refs.workflow_tools.add(ref.provider_id)
            elif ref.provider_type == API_PROVIDER:
                refs.api_tools.add(ref.provider_id)
            elif ref.provider_type == MCP_PROVIDER:
                name = (
                    node.get("provider_show_name")
                    if ref.legacy
                    else (node.get("provider_name") or node.get("provider"))
                )
                if name or ref.provider_id not in refs.mcp_providers:
                    refs.mcp_providers[ref.provider_id] = str(name or "")
            elif ref.provider_type in CREDENTIALED_PROVIDERS:
                refs.builtin_tools.setdefault(ref.provider_id, set()).add(credential_of(node) or "")
        refs.models.update(model_refs(node))

        dataset_ids = node.get("dataset_ids")
        if isinstance(dataset_ids, list):
            for dataset_id in dataset_ids:
                if isinstance(dataset_id, str) and dataset_id:
                    refs.datasets.setdefault(dataset_id, "")
        dataset = node.get("dataset")
        if isinstance(dataset, Mapping) and isinstance(dataset.get("id"), str):
            refs.datasets.setdefault(dataset["id"], str(dataset.get("name") or ""))
        datasets = node.get("datasets")
        if isinstance(datasets, list):
            for item in datasets:
                if isinstance(item, Mapping) and isinstance(item.get("id"), str) and item.get("id"):
                    refs.datasets[item["id"]] = str(item.get("name") or refs.datasets.get(item["id"]) or "")
    return refs


@dataclass
class Remap:
    """What a source reference becomes in the target workspace.

    ``tool_ids`` covers workflow and API tools together, since both are ``provider_id`` values and
    ids never collide across tables. ``tool_names`` carries a tool's new name when it had to be
    renamed, because tool nodes repeat the name next to the id and the runtime reads both.
    ``mcp_ids`` maps every form a source MCP reference can take -- its server identifier and its
    row id -- to the server identifier here, which is what the runtime resolves.
    ``credential_ids`` maps a source tool credential to the one here.
    ``dataset_ids`` maps a source knowledge base to the one the target has under the same name.
    """

    tool_ids: dict[str, str] = field(default_factory=dict)
    tool_names: dict[str, str] = field(default_factory=dict)
    mcp_ids: dict[str, str] = field(default_factory=dict)
    credential_ids: dict[str, str] = field(default_factory=dict)
    dataset_ids: dict[str, str] = field(default_factory=dict)


def rewrite(
    document: Any,
    remap: Remap,
    *,
    decrypt_dataset_id: Callable[[str], str | None] | None = None,
    credential_exists: Callable[[str], bool] | None = None,
) -> Any:
    """Point every reference in ``document`` at what ``remap`` says it became. Mutates in place.

    ``decrypt_dataset_id`` turns an exported, tenant-encrypted ``dataset_ids`` entry back into an
    id. Upstream encrypts those with a key derived from the *source* tenant id, so the target can
    never decrypt them on its own -- which is why a plain DSL import silently drops every knowledge
    base. A rewritten entry is left as the plain target id, which upstream's import accepts as-is.

    ``credential_exists`` says whether a credential id names a credential here. A pinned credential
    that ``remap`` does not map and that does not exist here is dropped, so the runtime falls back
    to this workspace's default credential for the tool instead of failing on a row that only the
    source has -- which is what a package exported with secrets used to do to every tool node.
    """
    for node in _walk(document):
        if not isinstance(node, dict):
            continue
        ref = tool_ref(node)
        if ref is not None and ref.id_key:
            if ref.provider_type in (WORKFLOW_PROVIDER, API_PROVIDER):
                target_id = remap.tool_ids.get(ref.provider_id)
                if target_id is not None:
                    node[ref.id_key] = target_id
                    new_name = remap.tool_names.get(ref.provider_id)
                    # 工作流工具只有同名入口；API 工具的操作名独立于供应商名称，不能一并改写。
                    if new_name and ref.provider_type == WORKFLOW_PROVIDER:
                        node["tool_name"] = new_name
                    if new_name and not ref.legacy:
                        for name_key in ("provider_name", "provider"):
                            if name_key in node:
                                node[name_key] = new_name
            elif ref.provider_type == MCP_PROVIDER:
                target_identifier = remap.mcp_ids.get(ref.provider_id)
                if target_identifier is not None:
                    node[ref.id_key] = target_identifier
        if ref is not None and ref.provider_type in CREDENTIALED_PROVIDERS:
            _rewrite_credential(node, remap, credential_exists)

        dataset_ids = node.get("dataset_ids")
        if isinstance(dataset_ids, list):
            rewritten = []
            for raw in dataset_ids:
                if not isinstance(raw, str):
                    continue
                plain = raw if raw in remap.dataset_ids else (decrypt_dataset_id(raw) if decrypt_dataset_id else raw)
                target = remap.dataset_ids.get(plain) if plain else None
                rewritten.append(target if target is not None else raw)
            node["dataset_ids"] = rewritten
        dataset = node.get("dataset")
        if isinstance(dataset, dict) and dataset.get("id") in remap.dataset_ids:
            dataset["id"] = remap.dataset_ids[dataset["id"]]
        datasets = node.get("datasets")
        if isinstance(datasets, list):
            for item in datasets:
                if isinstance(item, dict) and item.get("id") in remap.dataset_ids:
                    item["id"] = remap.dataset_ids[item["id"]]
    return document


def _rewrite_credential(node: dict[str, Any], remap: Remap, exists: Callable[[str], bool] | None) -> None:
    credential_id = node.get("credential_id")
    if isinstance(credential_id, str) and credential_id:
        if credential_id in remap.credential_ids:
            node["credential_id"] = remap.credential_ids[credential_id]
        elif exists is not None and not exists(credential_id):
            node.pop("credential_id")
    ref = node.get("credential_ref")
    if isinstance(ref, dict) and isinstance(ref.get("id"), str) and ref["id"]:
        if ref["id"] in remap.credential_ids:
            ref["id"] = remap.credential_ids[ref["id"]]
        elif exists is not None and not exists(ref["id"]):
            node["credential_ref"] = None
            if node.get("credential_type") in ("api-key", "oauth2"):
                # A Soul tool that claims a credential type must name one (``AgentSoulDifyToolConfig``).
                node["credential_type"] = "unauthorized"


def agent_file_refs(soul: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The files an Agent Soul carries itself: ``config_skills`` and ``config_files`` entries."""
    refs: list[dict[str, Any]] = []
    for section, kind in (("config_skills", "skill"), ("config_files", "file")):
        for item in soul.get(section) or []:
            if isinstance(item, Mapping) and item.get("name"):
                refs.append({"section": section, "kind": kind, **item})
    return refs
