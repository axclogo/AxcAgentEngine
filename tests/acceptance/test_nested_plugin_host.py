"""Relocated plugins keep their Host contracts and resource ownership. 插件移动层级后保持宿主契约与资源归属。"""

import importlib
import json
import sys

import pytest

from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, RunOptions, create_host
from tests.docs.models import ScriptedModel, tool
from tests.plugin_inventory import discover_plugins

CONTRACT_SOURCE = """from typing import Protocol, runtime_checkable
from axc_agent_engine.kernel import ServiceKey

@runtime_checkable
class JournalPort(Protocol):
	def record(self, note: str) -> str: ...

JOURNAL = ServiceKey[JournalPort]("portable.journal", JournalPort)
"""

PROVIDER_SOURCE = """from pathlib import Path
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.kernel import load_manifest
from .contracts import JOURNAL, JournalPort

class JournalProvider(BasePlugin):
	category = "capability"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (JOURNAL,)
	required_resources = ("journal",)
	config_schema = config_schema([])

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self.journal = plugin_ctx.resources.require("journal", JournalPort)
		plugin_ctx.capabilities.provide(JOURNAL, self.journal)
		self.journal.record("provider:started")

	async def close(self):
		self.journal.record("provider:closed")

"""

WRITER_SOURCE = """from pathlib import Path
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from __JOURNAL_MODULE__.contracts import JOURNAL

class NoteWriter(BasePlugin):
	category = "capability"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = (JOURNAL,)
	config_schema = config_schema([])
	tool_declarations = (ToolDeclaration(
		"append_note", "Append note", "Append note", description="Persist a journal note.",
		parameters={"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]},
		invocation="agent", availability=None,
	),)

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self.journal = plugin_ctx.capabilities.require(JOURNAL)
		self.journal.record("writer:started")

	def get_tools(self):
		return [ToolDefinition.from_declaration(
			self.tool_declarations[0], ToolExecution(execute=self.append_note),
		)]

	async def append_note(self, arguments, context):
		return ToolOutput.text(self.journal.record(arguments["note"]))

	async def close(self):
		self.journal.record("writer:closed")
"""

AGENT_YAML = """name: portable_agent
plugins:
  portable_writer: {enabled: true}
  react: {enabled: true}
  portable_resource: {enabled: true}
"""


class FileJournal:
	def __init__(self, path):
		self.file = path.open("w", encoding="utf-8")

	def record(self, note):
		self.file.write(note + "\n")
		self.file.flush()
		return f"recorded:{note}"

	def close(self):
		self.file.close()


def _write_manifest(package, identifier, *, dependencies=(), provides=(), requires=()):
	entry = {
		"id": identifier,
		"dependencies": list(dependencies),
		"provides": list(provides),
		"requires": list(requires),
	}
	(package / "manifest.json").write_text(
		json.dumps(
			{
				"schema_version": 1,
				"id": identifier,
				"name": "便携笔记",
				"name_en": "Portable notes",
				"description": "宿主日志与依赖写入器。",
				"description_en": "A host journal and dependent writer",
				"version": "1.0.0",
				"entrypoints": {"behavior": entry},
			}
		)
	)


def _write_nested_plugins(root, depth):
	writer = root.joinpath(*[f"category_{index}" for index in range(depth)], "implementation")
	provider = root / "journal_implementation"
	writer_source = WRITER_SOURCE.replace("__JOURNAL_MODULE__", root.name + ".journal_implementation")
	for package, source in ((writer, writer_source), (provider, PROVIDER_SOURCE)):
		package.mkdir(parents=True)
		for directory in (package, *package.parents):
			if directory == root.parent:
				break
			(directory / "__init__.py").write_text("__all__ = []\n")
		(package / "plugin.py").write_text(source)
		(package / "README.md").write_text("# Portable journal\nThe host owns its mounted journal.\n")
		(package / "README.zh-CN.md").write_text("# 可移动日志插件\n挂载的日志由宿主持有。\n")
	(provider / "contracts.py").write_text(CONTRACT_SOURCE)
	_write_manifest(provider, "portable_resource", provides=("portable.journal",))
	_write_manifest(writer, "portable_writer", dependencies=("portable_resource",), requires=("portable.journal",))
	return writer


@pytest.fixture(params=[1, 3, 5])
def nested_plugin_types(tmp_path, monkeypatch, request):
	prefix = f"nested_host_{request.param}"
	root = tmp_path / prefix
	package = _write_nested_plugins(root, request.param)
	monkeypatch.syspath_prepend(str(tmp_path))
	inventory = {item.entries[0].package_id: item for item in discover_plugins(root, module_prefix=prefix)}
	writer = inventory["portable_writer"]
	assert len(inventory) == 2 and writer.root == package
	assert writer.entries[0].package_id != package.name
	assert len(writer.relative_path.parts) == request.param + 1
	assert not any(name.startswith(prefix + ".") for name in sys.modules)
	writer_module = importlib.import_module(writer.module + ".plugin")
	provider_module = importlib.import_module(inventory["portable_resource"].module + ".plugin")
	return writer_module.NoteWriter, provider_module.JournalProvider


async def test_explicit_nested_plugin_runs_with_unchanged_ids_and_closes_in_dependency_order(
	tmp_path, nested_plugin_types
):
	writer, provider = nested_plugin_types
	registry = PluginRegistry()
	registry.register_plugins([writer, ReActPlugin, provider])
	host = create_host(plugin_registry=registry)
	model = ScriptedModel([[tool("append_note", {"note": "delivered"})], "receipt acknowledged"])
	config = tmp_path / "agent.yaml"
	config.write_text(AGENT_YAML)
	ledger = tmp_path / "journal.txt"
	journal = FileJournal(ledger)
	try:
		agent = await host.load_agent_template(config).instantiate(
			models=AgentModels(default=model), mounts={"journal": journal}
		)
		assert await agent.run("record delivery", options=RunOptions(stream=False)) == "receipt acknowledged"
		assert "recorded:delivered" in model.requests[-1][0][-1]["content"]
		await host.close()
		await host.close()
		assert not journal.file.closed and not model.closed
		journal.record("host:still-owned")
		assert ledger.read_text().splitlines() == [
			"provider:started",
			"writer:started",
			"delivered",
			"writer:closed",
			"provider:closed",
			"host:still-owned",
		]
	finally:
		await host.close()
		journal.close()
	assert journal.file.closed
