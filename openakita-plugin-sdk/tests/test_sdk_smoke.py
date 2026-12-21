"""Basic smoke tests for the OpenAkita Plugin SDK."""

from __future__ import annotations

import openakita_plugin_sdk as sdk
from openakita_plugin_sdk import PluginBase, PluginManifest, tool_definition
from openakita_plugin_sdk.testing import assert_plugin_loads


def test_version_exports() -> None:
    assert sdk.SDK_VERSION
    assert sdk.__version__ == sdk.SDK_VERSION
    assert sdk.PLUGIN_API_VERSION


def test_tool_definition_builds_schema() -> None:
    definition = tool_definition(
        "echo",
        "Echo input back",
        {"type": "object", "properties": {"value": {"type": "string"}}},
    )
    assert definition["function"]["name"] == "echo"


def test_plugin_base_loads() -> None:
    class DummyPlugin(PluginBase):
        manifest = PluginManifest(
            id="test-dummy",
            name="Dummy",
            version="0.1.0",
            plugin_type="tool",
            description="test",
        )

        def on_load(self, api) -> None:
            api.log("loaded")

    plugin = DummyPlugin()
    api = assert_plugin_loads(plugin)
    assert any("loaded" in msg for _level, msg in api.logs)
