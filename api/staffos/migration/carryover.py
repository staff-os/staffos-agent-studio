"""Keep what makes an overwritten resource work: secrets, credentials and bindings the package lacks.

A package exported without secrets is blank exactly where a running resource is wired to its
environment: upstream's DSL export empties secret environment variables and drops tool nodes'
``credential_id``; the portable agent package nulls the model's and every tool's
``credential_ref``, marks tools ``unauthorized`` and keeps only the names of secret references.
Overwriting a working app or agent with that document as it is would leave it unable to call its
model, its tools or its APIs -- the update would break what it was meant to update.

So before an overwrite, the target's current document is laid over the incoming one, and every
*sensitive* field the incoming one has blank is taken from the target. Nothing else is: prompts,
graph, parameters and every other setting are the package's, which is the point of overwriting.
"Blank" means missing, ``None``, ``""`` or an ``unauthorized`` credential type; a value the package
does carry wins, so a package exported with secrets still brings its own.

Lists are aligned by identity rather than position -- nodes by ``id``, variables by ``name``, tools
by provider and tool name -- so a node added or a tool reordered in the new version does not pick
up another one's credential. Items with no counterpart are left as the package has them.
"""

from __future__ import annotations

from typing import Any

#: Keys tried, in order, to pair list items up; the first set every item on both sides has wins.
_IDENTITY_KEYS: tuple[tuple[str, ...], ...] = (
    ("id",),
    ("provider_id", "tool_name"),
    ("provider_name", "tool_name"),
    ("provider", "tool_name"),
    ("name",),
    ("key",),
    ("env_name",),
    ("variable",),
)

#: File locators are restored from the package's own files (see ``importer._restore_files_in_soul``),
#: never borrowed from the target, which may hold a different file under the same entry.
_NEVER_CARRIED = frozenset({"file_id", "upload_file_id", "is_missing"})


def is_sensitive(key: str) -> bool:
    """The same notion of sensitive as upstream's ``_strip_sensitive_values``."""
    normalized = key.lower()
    return (
        "credential" in normalized
        or "secret" in normalized
        or "password" in normalized
        or normalized in {"api_key", "token", "access_token", "refresh_token"}
    )


def _blank(key: str, value: Any) -> bool:
    if value is None or value in ("", [], {}):
        return True
    return key.lower() == "credential_type" and value == "unauthorized"


def carry_over(new: Any, old: Any, *, within_sensitive: bool = False) -> int:
    """Fill ``new``'s blank sensitive fields from ``old`` in place; returns how many were filled."""
    filled = 0
    if isinstance(new, dict) and isinstance(old, dict):
        # A secret environment variable keeps its value under ``value``, which is not a sensitive
        # name on its own -- the type says it is one.
        if (
            new.get("value_type") == "secret"
            and old.get("value_type") == "secret"
            and _blank("value", new.get("value"))
            and not _blank("value", old.get("value"))
        ):
            new["value"] = old["value"]
            filled += 1
        for key, old_value in old.items():
            if key in _NEVER_CARRIED:
                continue
            sensitive = within_sensitive or is_sensitive(key)
            if key not in new or _blank(key, new.get(key)):
                if sensitive and not _blank(key, old_value):
                    new[key] = old_value
                    filled += 1
                continue
            filled += carry_over(new[key], old_value, within_sensitive=sensitive)
    elif isinstance(new, list) and isinstance(old, list):
        for new_item, old_item in _pairs(new, old):
            filled += carry_over(new_item, old_item, within_sensitive=within_sensitive)
    return filled


def _pairs(new: list[Any], old: list[Any]) -> list[tuple[Any, Any]]:
    new_dicts = [item for item in new if isinstance(item, dict)]
    old_dicts = [item for item in old if isinstance(item, dict)]
    if not new_dicts or not old_dicts:
        return []
    for keys in _IDENTITY_KEYS:
        if all(all(item.get(key) not in (None, "") for key in keys) for item in [*new_dicts, *old_dicts]):
            by_identity = {tuple(item[key] for key in keys): item for item in old_dicts}
            return [
                (item, by_identity[identity])
                for item in new_dicts
                if (identity := tuple(item[key] for key in keys)) in by_identity
            ]
    # No identity to go by: only a list that kept its shape is paired, item by item.
    return list(zip(new_dicts, old_dicts)) if len(new_dicts) == len(old_dicts) == len(new) == len(old) else []


def keep_target_datasets(new: Any, old: Any, known: set[str]) -> int:
    """Where the package names knowledge bases this environment does not have, keep the target's.

    Knowledge bases do not travel; an import points references at the same-named one here
    (``planner.match_datasets``). One with no such counterpart would otherwise vanish from the
    overwritten node, and the retrieval it was doing with it. ``known`` is every knowledge base id
    in this workspace. Returns how many references were kept.
    """
    kept = 0
    if isinstance(new, dict) and isinstance(old, dict):
        for key, old_value in old.items():
            if key not in new:
                continue
            if key == "dataset_ids" and isinstance(new[key], list) and isinstance(old_value, list):
                merged, added = _merge_ids(new[key], old_value, known, lambda item: item)
                new[key], kept = merged, kept + added
            elif key == "datasets" and isinstance(new[key], list) and isinstance(old_value, list):
                # Chat apps: ``dataset_configs.datasets.datasets[].dataset.id``.
                merged, added = _merge_ids(new[key], old_value, known, _chat_dataset_id)
                new[key], kept = merged, kept + added
                if not added:
                    kept += keep_target_datasets(new[key], old_value, known)
            else:
                kept += keep_target_datasets(new[key], old_value, known)
    elif isinstance(new, list) and isinstance(old, list):
        for new_item, old_item in _pairs(new, old):
            kept += keep_target_datasets(new_item, old_item, known)
    return kept


def _chat_dataset_id(item: Any) -> Any:
    dataset = item.get("dataset") if isinstance(item, dict) else None
    return dataset.get("id") if isinstance(dataset, dict) else None


def _merge_ids(new: list[Any], old: list[Any], known: set[str], identify: Any) -> tuple[list[Any], int]:
    if all(identify(item) in known for item in new if identify(item) is not None):
        return new, 0
    merged = [item for item in new if identify(item) is None or identify(item) in known]
    present = {identify(item) for item in merged}
    added = [item for item in old if identify(item) in known and identify(item) not in present]
    return merged + added, len(added)
