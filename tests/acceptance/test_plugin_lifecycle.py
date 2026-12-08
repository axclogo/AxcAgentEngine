"""Exercise plugin ownership through a working Agent and files. 通过实际 Agent 与文件操作验收插件所有权。"""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Protocol, runtime_checkable

import pytest

from axc_agent_engine.bundles.default import create_runtime_kernel, runtime_scope
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.errors import PluginInitError
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.runtime_services import AGENT_HOST_FACTORY
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse, ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import Plugin, ServiceKey, load_manifest
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry


@runtime_checkable
class JournalPort(Protocol):
	async def append(self, note: str) -> str: ...


JOURNAL = ServiceKey[JournalPort]("acceptance.journal", JournalPort)
WRITER = ServiceKey[Callable[[str], Awaitable[str]]]("acceptance.writer", Callable)


class FileJournal:
	def __init__(self, path, *, blocked=False, close_failures=0):
		self.file = path.open("a", encoding="utf-8")
		self.started = asyncio.Event()
		self.release = asyncio.Event()
		self.close_failures = close_failures
		self.close_calls = 0
		if not blocked:
			self.release.set()

	async def append(self, note):
		self.started.set()
		await self.release.wait()
		self.file.write(f"{note}\n")
		self.file.flush()
		return f"recorded:{note}"

	async def close(self):
		self.close_calls += 1
		if self.close_failures:
			self.close_failures -= 1
			raise OSError("journal flush temporarily unavailable")
		self.file.close()


class ToolConversation:
	"""Deterministic host model executes the advertised tool. 确定性宿主模型实际调用公布的工具。"""

	model = "offline-tool-conversation"
	tool_name_mapping = None

	def __init__(self):
		self.requests = []
		self.closed = False

	async def chat(self, messages, tools=None, **kwargs):
		self.requests.append((messages, tools))
		if messages[-1]["role"] == "tool":
			return LLMResponse(message=LLMMessage(content=messages[-1]["content"]))
		assert any(tool["function"]["name"] == "record_note" for tool in tools)
		note = next(message["content"] for message in reversed(messages) if message["role"] == "user")
		call = {"name": "record_note", "arguments": json.dumps({"note": note})}
		return LLMResponse(message=LLMMessage(tool_calls=[{"id": "write-note", "type": "function", "function": call}]))

	async def stream(self, messages, tools=None, **kwargs):
		raise AssertionError("This acceptance host explicitly selects buffered model calls")
		yield

	async def ask(self, prompt, **kwargs):
		raise AssertionError("This acceptance flow must use the tool-capable chat contract")

	async def close(self):
		self.closed = True


def manifest_file(directory, identifier, provides=(), requires=()):
	directory.mkdir(parents=True, exist_ok=True)
	path = directory / "manifest.json"
	entrypoint = "runtime" if identifier == "journal" else "behavior"
	path.write_text(
		json.dumps(
			{
				"schema_version": 1,
				"id": identifier,
				"name": f"验收 {identifier}",
				"name_en": f"Acceptance {identifier}",
				"description": "通过公开插件契约集成的第三方文件日志。",
				"description_en": "Third-party file journal integration used through the public plugin contracts.",
				"version": "1.0.0",
				"entrypoints": {
					entrypoint: {
						"id": identifier,
						"dependencies": [],
						"provides": [key.name for key in provides],
						"requires": [key.name for key in requires],
					}
				},
			}
		),
		encoding="utf-8",
	)
	return load_manifest(path, entrypoint)


def journal_plugin(directory, journal, *, fail_setup=False):
	manifest = manifest_file(directory / "journal", "journal", (JOURNAL,))

	def setup(scope):
		scope.defer(journal.close)
		scope.provide(JOURNAL, journal)
		if fail_setup:
			raise OSError("journal initialization interrupted")

	return Plugin(manifest, setup, services=(JOURNAL,))


def relay_type(directory, log):
	declaration = manifest_file(directory / "relay", "relay", (WRITER,), (JOURNAL,))

	class Relay(BasePlugin):
		category = "capability"
		manifest = declaration
		services = JOURNAL, WRITER
		config_schema = config_schema([])

		def initialize(self, config, plugin_ctx):
			self.journal = plugin_ctx.capabilities.require(JOURNAL)
			plugin_ctx.capabilities.provide(WRITER, self.journal.append)
			log.append("relay:start")

		async def close(self):
			log.append("relay:close")

	return Relay


def tool_type(directory, log, fail_initialize=False, close_failures=0):
	declaration = manifest_file(directory / "notes", "notes", requires=(WRITER,))

	class Notes(BasePlugin):
		category = "capability"
		manifest = declaration
		services = (WRITER,)
		config_schema = config_schema([])
		tool_declarations = (
			ToolDeclaration(
				"record_note",
				"Record note",
				"Record note",
				description="Persist the supplied note in the host journal.",
				parameters={"type": "object", "properties": {"note": {"type": "string"}}, "required": ["note"]},
				invocation="agent",
				availability=None,
			),
		)

		def __init__(self):
			self.close_failures = close_failures

		def initialize(self, config, plugin_ctx):
			self.writer = plugin_ctx.capabilities.require(WRITER)
			log.append("notes:start")
			if fail_initialize:
				raise OSError("notes initialization interrupted")

		async def record(self, arguments, ctx):
			return ToolOutput.text(await self.writer(arguments["note"]))

		def get_tools(self):
			return [ToolDefinition.from_declaration(self.tool_declarations[0], ToolExecution(execute=self.record))]

		async def close(self):
			if self.close_failures:
				self.close_failures -= 1
				log.append("notes:close-failed")
				raise OSError("notes cleanup interrupted")
			if close_failures:
				await self.writer("cleanup recovered")
			log.append("notes:close")

	return Notes


def agent_host(directory, parent, log, *, fail_initialize=False, close_failures=0):
	registry = PluginRegistry()
	registry.register_plugins(
		[ReActPlugin, tool_type(directory, log, fail_initialize, close_failures), relay_type(directory, log)]
	)
	with runtime_scope(parent) as kernel:
		host = kernel.require(AGENT_HOST_FACTORY)(kernel=kernel, plugin_registry=registry)
	path = directory / "agent.yaml"
	path.write_text(
		"name: journal-agent\nplugins:\n  notes: {enabled: true}\n  react: {enabled: true}\n  relay: {enabled: true}\n"
	)
	return host, host.load_agent_template(str(path))


async def test_public_agent_lifecycle_rejects_live_unload_then_reassembles(tmp_path):
	parent, log, model = create_runtime_kernel(), [], ToolConversation()
	path = tmp_path / "notes.txt"
	journal = FileJournal(path, blocked=True, close_failures=1)
	await parent.mount((journal_plugin(tmp_path, journal),))
	host, template = agent_host(tmp_path, parent, log)
	agent = await template.instantiate(models=AgentModels(default=model))
	run = asyncio.create_task(agent.run("first"))
	await asyncio.wait_for(journal.started.wait(), 2)
	with pytest.raises(ValueError, match="dependants"):
		await parent.unmount("journal")
	assert not journal.file.closed and not run.done()
	journal.release.set()
	assert await run == "recorded:first"
	await host.unload_agent("journal-agent")
	assert log == ["relay:start", "notes:start", "notes:close", "relay:close"]
	with pytest.raises(ExceptionGroup, match="Scope cleanup failed"):
		await parent.unmount("journal")
	assert not journal.file.closed and journal.close_calls == 1
	await parent.unmount("journal")
	assert journal.file.closed and journal.close_calls == 2
	with pytest.raises(LookupError, match="acceptance.journal"):
		parent.require(JOURNAL)
	replacement = FileJournal(path)
	await parent.mount((journal_plugin(tmp_path, replacement),))
	agent = await template.instantiate(models=AgentModels(default=model))
	assert await agent.run("second") == "recorded:second"
	await host.close()
	await parent.unmount("journal")
	assert path.read_text() == "first\nsecond\n"
	assert replacement.file.closed and len(model.requests) == 4 and not model.closed
	await parent.close()
	await model.close()


async def test_failed_runtime_activation_rolls_back_before_real_agent_retry(tmp_path):
	parent, log, model = create_runtime_kernel(), [], ToolConversation()
	failed = FileJournal(tmp_path / "failed.txt")
	with pytest.raises(OSError, match="initialization interrupted"):
		await parent.mount((journal_plugin(tmp_path, failed, fail_setup=True),))
	assert failed.file.closed and failed.close_calls == 1
	with pytest.raises(LookupError, match="acceptance.journal"):
		parent.require(JOURNAL)
	replacement = FileJournal(tmp_path / "replacement.txt")
	await parent.mount((journal_plugin(tmp_path, replacement),))
	host, template = agent_host(tmp_path, parent, log)
	agent = await template.instantiate(models=AgentModels(default=model))
	assert await agent.run("after rollback") == "recorded:after rollback"
	await host.close()
	await parent.close()
	assert replacement.file.closed
	assert (tmp_path / "replacement.txt").read_text() == "after rollback\n"
	await model.close()


async def test_behavior_initialization_failure_releases_runtime_borrow_for_replacement(tmp_path):
	parent, log, model = create_runtime_kernel(), [], ToolConversation()
	journal = FileJournal(tmp_path / "notes.txt")
	await parent.mount((journal_plugin(tmp_path, journal),))
	host, template = agent_host(tmp_path, parent, log, fail_initialize=True)
	with pytest.raises(PluginInitError, match="notes initialization interrupted"):
		await template.instantiate(models=AgentModels(default=model))
	assert host.list_agents() == []
	assert log == ["relay:start", "notes:start", "notes:close", "relay:close"]
	await parent.unmount("journal")
	assert journal.file.closed and not model.requests
	await host.close()
	replacement = FileJournal(tmp_path / "notes.txt")
	await parent.mount((journal_plugin(tmp_path, replacement),))
	host, template = agent_host(tmp_path, parent, log)
	agent = await template.instantiate(models=AgentModels(default=model))
	assert await agent.run("after failed behavior") == "recorded:after failed behavior"
	await host.close()
	await parent.close()
	assert (tmp_path / "notes.txt").read_text() == "after failed behavior\n"
	await model.close()


async def test_failed_initialization_cleanup_keeps_borrowed_provider_until_recovery(tmp_path):
	parent, log, model = create_runtime_kernel(), [], ToolConversation()
	journal = FileJournal(tmp_path / "notes.txt")
	await parent.mount((journal_plugin(tmp_path, journal),))
	host, template = agent_host(tmp_path, parent, log, fail_initialize=True, close_failures=1)
	with pytest.raises(ExceptionGroup, match="initialization and rollback failed"):
		await template.instantiate(models=AgentModels(default=model))
	assert log == ["relay:start", "notes:start", "notes:close-failed"]
	with pytest.raises(ValueError, match="dependants"):
		await parent.unmount("journal")
	assert not journal.file.closed
	await host.close()
	assert log == ["relay:start", "notes:start", "notes:close-failed", "notes:close", "relay:close"]
	assert (tmp_path / "notes.txt").read_text() == "cleanup recovered\n"
	await parent.unmount("journal")
	assert journal.file.closed
	await parent.close()
	await model.close()
