"""The package format and the reference walker -- the two pieces everything else trusts."""

from __future__ import annotations

import io
import json
import zipfile
from datetime import datetime

import pytest

from configs import dify_config
from staffos.migration import refs
from staffos.migration.importer import dependency_order
from staffos.migration.package import (
    MANIFEST_PATH,
    Manifest,
    PackageError,
    PackageReader,
    PackageResource,
    PackageSource,
    PackageWriter,
    ResourceType,
    resource_key,
)


def _manifest() -> Manifest:
    return Manifest(source=PackageSource(tenant_id="source-tenant", exported_at=datetime(2026, 10, 22)))


def _resource(resource_type: ResourceType, resource_id: str, *depends_on: str) -> PackageResource:
    return PackageResource(
        key=resource_key(resource_type, resource_id),
        type=resource_type,
        id=resource_id,
        name=resource_id,
        depends_on=list(depends_on),
    )


def _zip(entries: dict[str, bytes]) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w") as archive:
        for path, payload in entries.items():
            archive.writestr(path, payload)
    return output.getvalue()


class TestPackage:
    def test_previous_package_identifier_remains_readable(self, monkeypatch):
        old_format = "previous-resource-migration"
        manifest = _manifest().model_dump(mode="json") | {"format": old_format}

        package = _zip({MANIFEST_PATH: json.dumps(manifest).encode()})
        with pytest.raises(PackageError):
            PackageReader.open(package)

        monkeypatch.setattr(dify_config, "STAFFOS_LEGACY_MIGRATION_PACKAGE_FORMAT", old_format)
        reader = PackageReader.open(package)

        assert reader.manifest.format == "staffos-resource-migration"

    def test_round_trip_keeps_payloads_and_deduplicates_files(self):
        writer = PackageWriter(_manifest())
        writer.add_resource(_resource(ResourceType.APP, "a1"), "app.yml", b"kind: app\n")
        first = writer.add_file(name="manual.pdf", payload=b"%PDF", mime_type="application/pdf")
        second = writer.add_file(name="copy.pdf", payload=b"%PDF", mime_type="application/pdf")

        reader = PackageReader.open(writer.build())

        assert first == second
        assert len(reader.manifest.files) == 1
        app = reader.manifest.resource("app:a1")
        assert app is not None
        assert app.path == "resources/app/a1/app.yml"
        assert reader.read_resource(app) == b"kind: app\n"
        assert reader.read_file(first) == b"%PDF"

    def test_a_zip_without_a_manifest_is_not_a_package(self):
        with pytest.raises(PackageError) as caught:
            PackageReader.open(_zip({"app.yml": b"kind: app"}))
        assert caught.value.code == "missing_manifest"

    def test_a_newer_format_is_refused_with_advice(self):
        manifest = _manifest().model_dump(mode="json") | {"format_version": 99}
        with pytest.raises(PackageError) as caught:
            PackageReader.open(_zip({MANIFEST_PATH: json.dumps(manifest).encode()}))
        assert caught.value.code == "unsupported_version"

    @pytest.mark.parametrize("path", ["../escape.yml", "/abs/app.yml", "resources/../../x", "other/app.yml"])
    def test_paths_outside_the_package_layout_are_refused(self, path: str):
        manifest = _manifest()
        resource = _resource(ResourceType.APP, "a1")
        resource.path = path
        manifest.resources.append(resource)
        with pytest.raises(PackageError) as caught:
            PackageReader.open(_zip({MANIFEST_PATH: manifest.model_dump_json().encode(), path: b"x"}))
        assert caught.value.code == "missing_entry"

    def test_a_tampered_payload_fails_its_checksum(self):
        writer = PackageWriter(_manifest())
        writer.add_resource(_resource(ResourceType.APP, "a1"), "app.yml", b"original")
        manifest = writer.manifest.model_dump_json().encode()
        reader = PackageReader.open(_zip({MANIFEST_PATH: manifest, "resources/app/a1/app.yml": b"tampered"}))

        with pytest.raises(PackageError) as caught:
            reader.read_resource(reader.manifest.resources[0])
        assert caught.value.code == "checksum_mismatch"

    def test_not_a_zip(self):
        with pytest.raises(PackageError) as caught:
            PackageReader.open(b"definitely not a zip")
        assert caught.value.code == "not_a_zip"


GRAPH = {
    "nodes": [
        {
            "id": "1",
            "data": {"type": "tool", "provider_type": "workflow", "provider_id": "wf-tool", "provider_name": "lookup"},
        },
        {
            "id": "2",
            "data": {"type": "tool", "provider_type": "api", "provider_id": "api-tool", "provider_name": "weather"},
        },
        {"id": "3", "data": {"type": "tool", "provider_type": "builtin", "provider_id": "langgenius/google/google"}},
        {"id": "4", "data": {"type": "tool", "provider_type": "mcp", "provider_id": "mcp-1", "provider_name": "jira"}},
        {"id": "5", "data": {"type": "knowledge-retrieval", "dataset_ids": ["ds-1"]}},
        # Nested where nothing was told to look: a tool inside an iteration's agent node.
        {
            "id": "6",
            "data": {
                "type": "agent",
                "agent_parameters": {
                    "tools": {
                        "value": [
                            {"provider_type": "workflow", "provider_id": "wf-tool-2", "provider_name": "nested"},
                        ]
                    }
                },
            },
        },
    ]
}


class TestRefs:
    def test_workflow_renames_retarget_modern_legacy_and_soul_tools_only(self):
        document = {
            "nodes": [
                {"provider_type": "workflow", "provider_id": "wf", "tool_name": "lookup"},
                {"type": "workflow", "provider_name": "wf", "tool_name": "lookup"},
                {"provider_type": "api", "provider_id": "api", "tool_name": "get_weather"},
            ],
            "soul": {
                "tools": {
                    "dify_tools": [
                        {"provider_type": "workflow", "provider_id": "wf", "tool_name": "lookup"},
                    ]
                }
            },
        }
        refs.rewrite(
            document,
            refs.Remap(
                tool_ids={"wf": "target-wf", "api": "target-api"},
                tool_names={"wf": "lookup_2", "api": "weather_2"},
            ),
        )
        assert [node["tool_name"] for node in document["nodes"]] == ["lookup_2", "lookup_2", "get_weather"]
        assert document["nodes"][1]["provider_name"] == "target-wf"
        assert document["soul"]["tools"]["dify_tools"][0]["tool_name"] == "lookup_2"

    def test_collects_every_shape_and_ignores_environment_independent_tools(self):
        found = refs.collect(GRAPH)

        assert found.workflow_tools == {"wf-tool", "wf-tool-2"}
        assert found.api_tools == {"api-tool"}
        assert found.mcp_providers == {"mcp-1": "jira"}
        assert set(found.datasets) == {"ds-1"}

    def test_collects_chat_model_config_and_soul_knowledge(self):
        model_config = {"dataset_configs": {"datasets": {"datasets": [{"dataset": {"enabled": True, "id": "ds-2"}}]}}}
        soul = {"knowledge": {"sets": [{"datasets": [{"id": "ds-3", "name": "制度库"}]}]}}

        assert set(refs.collect(model_config).datasets) == {"ds-2"}
        assert refs.collect(soul).datasets == {"ds-3": "制度库"}

    def test_rewrite_points_tools_and_knowledge_at_the_target(self):
        document = json.loads(json.dumps(GRAPH))
        remap = refs.Remap(
            tool_ids={"wf-tool": "wf-new", "api-tool": "api-new"},
            tool_names={"wf-tool": "lookup_2"},
            dataset_ids={"ds-1": "ds-target"},
        )

        refs.rewrite(document, remap)

        nodes = {node["id"]: node["data"] for node in document["nodes"]}
        assert nodes["1"]["provider_id"] == "wf-new"
        assert nodes["1"]["provider_name"] == "lookup_2"
        assert nodes["2"]["provider_id"] == "api-new"
        assert nodes["2"]["provider_name"] == "weather"
        assert nodes["3"]["provider_id"] == "langgenius/google/google"
        assert nodes["5"]["dataset_ids"] == ["ds-target"]

    def test_rewrite_decrypts_exported_dataset_ids_with_the_source_key(self):
        document = {"nodes": [{"data": {"dataset_ids": ["ENCRYPTED", "UNKNOWN"]}}]}
        remap = refs.Remap(dataset_ids={"ds-1": "ds-target"})

        refs.rewrite(document, remap, decrypt_dataset_id=lambda value: "ds-1" if value == "ENCRYPTED" else None)

        # The unmatched one is left as the source had it, for upstream to report as missing.
        assert document["nodes"][0]["data"]["dataset_ids"] == ["ds-target", "UNKNOWN"]


class TestDependencyOrder:
    def test_dependencies_come_first_and_types_break_ties(self):
        app_b = _resource(ResourceType.APP, "b")
        tool = _resource(ResourceType.WORKFLOW_TOOL, "t", "app:b")
        skill = _resource(ResourceType.SKILL, "s")
        app_a = _resource(ResourceType.APP, "a", "workflow_tool:t", "skill:s")
        agent = _resource(ResourceType.AGENT, "g", "skill:s", "workflow_tool:t")

        ordered, cyclic = dependency_order([agent, app_a, tool, skill, app_b])

        keys = [item.key for item in ordered]
        assert cyclic == []
        assert keys.index("skill:s") < keys.index("app:a")
        assert keys.index("app:b") < keys.index("workflow_tool:t") < keys.index("app:a")
        assert keys.index("workflow_tool:t") < keys.index("agent:g")

    def test_a_cycle_is_released_and_reported(self):
        app = _resource(ResourceType.APP, "a", "workflow_tool:t")
        tool = _resource(ResourceType.WORKFLOW_TOOL, "t", "app:a")

        ordered, cyclic = dependency_order([tool, app])

        assert {item.key for item in ordered} == {"app:a", "workflow_tool:t"}
        assert cyclic == ["app:a"]

    def test_dependencies_outside_the_package_do_not_block(self):
        app = _resource(ResourceType.APP, "a", "skill:not-packaged")

        ordered, cyclic = dependency_order([app])

        assert [item.key for item in ordered] == ["app:a"]
        assert cyclic == []
