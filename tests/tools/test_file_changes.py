"""File receipts and approval consistency through real calls. 真实工具调用的差异回执与审批一致性。"""

import asyncio
import hashlib
import json
from dataclasses import replace
from pathlib import Path

import pytest

from axc_agent_engine.extensions import PluginContext
from axc_agent_engine.extensions.execution import ExecutionConfig, ExecutionContext
from axc_agent_engine.extensions.file_change import FileChange
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.governance.human_in_the_loop.plugin import HumanInTheLoopPlugin
from axc_agent_engine.plugins.general.integration.builtin_tools.plugin import BuiltinToolsPlugin
from axc_agent_engine.plugins.general.integration.builtin_tools.tool_definitions import builtin_tool_definitions
from axc_agent_engine.plugins.runtime.tool_runtime.tools.registry import ToolRegistry
from tests.interaction_fixtures import interaction_channel, no_interaction
from tests.manifests import behavior_manifest
from tests.tool_host import host_tool_calls as execute_tool_calls
from tests.tooling import declared_tool


@pytest.mark.parametrize(
	"case",
	[
		("file_write", None, {"content": "a\nb\n"}, b"a\nb\n", "create", (2, 0)),
		("file_write", b"a\n", {"content": "b\n"}, b"b\n", "modify", (1, 1)),
		("file_append", None, {"content": "a\n"}, b"a\n", "create", (1, 0)),
		("file_append", b"a\n", {"content": "b\n"}, b"a\nb\n", "append", (1, 0)),
		(
			"file_edit",
			b"a\na\n",
			{"old_string": "a", "new_string": "b", "replace_all": True},
			b"b\nb\n",
			"modify",
			(2, 2),
		),
	],
)
async def test_preview_equals_committed_change(tmp_path: Path, case: tuple) -> None:
	name, before, args, after, operation, counts = case
	path = tmp_path / "f.txt"
	if before is not None:
		path.write_bytes(before)
	tool = builtin_tool_definitions()[name]
	args = {"path": "f.txt", **args}
	preview = await tool.preview(args, {"workspace": str(tmp_path)})
	assert (path.read_bytes() if path.exists() else None) == before
	result = await tool.execute(
		args, {"workspace": str(tmp_path), "approved_file_changes": preview.metadata["file_changes"]}
	)
	assert not result.is_error and path.read_bytes() == after
	assert result.metadata == preview.metadata
	change = FileChange(**result.metadata["file_changes"][0])
	assert change.operation == operation and (change.added, change.removed) == counts
	assert change.before_sha256 == (hashlib.sha256(before).hexdigest() if before is not None else None)
	assert change.after_sha256 == hashlib.sha256(after).hexdigest()
	assert change.diff.startswith("--- a/f.txt\n+++ b/f.txt\n")
	assert ToolOutput.from_dict(json.loads(json.dumps(result.to_dict()))).metadata == result.metadata


@pytest.mark.parametrize("before", [b"\0abc", b"\xffabc"])
async def test_binary_write_and_append(tmp_path: Path, before: bytes) -> None:
	for name in ("file_write", "file_append"):
		(tmp_path / "binary").write_bytes(before)
		output = await builtin_tool_definitions()[name].execute(
			{"path": "binary", "content": "new"}, {"workspace": str(tmp_path)}
		)
		change = output.metadata["file_changes"][0]
		assert change["binary"] and change["diff"] == "" and change["added"] == change["removed"] == 0


async def test_configured_diff_limit_counts_all_changes(tmp_path: Path) -> None:
	plugin = BuiltinToolsPlugin()
	plugin.initialize({"load": ["file_write"], "defer": ["file_write"], "diff_max_bytes": 43}, PluginContext())
	tool = next(t for t in plugin.get_tools() if t.name == "file_write")
	result = await tool.execute({"path": "large", "content": "汉字\n" * 100}, {"workspace": str(tmp_path)})
	change = result.metadata["file_changes"][0]
	assert change["truncated"] and len(change["diff"].encode()) <= 43 and change["added"] == 100
	assert tool.preview is not None


def invocation(tmp_path: Path, name: str, args: dict) -> tuple:
	registry = ToolRegistry()
	registry.register(builtin_tool_definitions()[name])
	hitl = HumanInTheLoopPlugin()
	hitl.initialize({"risk_threshold": "safe", "approval_timeout": 2}, PluginContext())
	ctx = ExecutionContext(
		config=ExecutionConfig(workspace=str(tmp_path), allowed_capabilities=frozenset({"file_write"}))
	)
	ctx.runtime.interaction_channel = interaction_channel()
	return registry, hitl, ctx, [{"name": name, "id": "write", "arguments": {"path": "f", **args}}]


@pytest.mark.parametrize("before", [None, b"original"])
async def test_approval_rejects_external_change(tmp_path: Path, before: bytes | None) -> None:
	path = tmp_path / "f"
	if before is not None:
		path.write_bytes(before)
	registry, hitl, ctx, calls = invocation(tmp_path, "file_write", {"content": "proposed"})
	operation = asyncio.create_task(execute_tool_calls(calls, registry, [hitl], ctx))
	request = await asyncio.wait_for(anext(ctx.runtime.interaction_channel), 1)
	assert request["type"] == "approval_request" and len(request["file_changes"]) == 1
	assert (path.read_bytes() if path.exists() else None) == before
	path.write_text("external change")
	ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": True})
	result = (await operation)[0]
	assert not result.success and "文件在审批期间已被修改" in result.error
	assert result.output is not None and result.output.is_error
	assert path.read_text() == "external change"


async def test_failed_preview_never_requests_approval(tmp_path: Path) -> None:
	(tmp_path / "f").write_text("unchanged")
	registry, hitl, ctx, calls = invocation(tmp_path, "file_edit", {"old_string": "missing", "new_string": "new"})
	result = (await execute_tool_calls(calls, registry, [hitl], ctx))[0]
	assert not result.success and "No matching text" in result.error
	assert await no_interaction(ctx.runtime.interaction_channel)
	assert (tmp_path / "f").read_text() == "unchanged"


async def test_approved_write_matches_card(tmp_path: Path) -> None:
	registry, hitl, ctx, calls = invocation(tmp_path, "file_write", {"content": "approved"})
	operation = asyncio.create_task(execute_tool_calls(calls, registry, [hitl], ctx))
	request = await asyncio.wait_for(anext(ctx.runtime.interaction_channel), 1)
	ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": True})
	result = (await operation)[0]
	assert result.success and result.output.metadata["file_changes"] == request["file_changes"]


@pytest.mark.parametrize(
	"name,args",
	[("file_edit", {"old_string": "x"}), ("file_append", {"create": False}), ("file_write", {"path": "../outside"})],
)
async def test_failed_tools_have_no_changes(tmp_path: Path, name: str, args: dict) -> None:
	result = await builtin_tool_definitions()[name].execute({"path": "missing", **args}, {"workspace": str(tmp_path)})
	assert result.is_error and "file_changes" not in result.metadata


async def test_file_changes_reach_tool_result_event(tmp_path: Path) -> None:
	from axc_agent_engine.extensions.events import EventType
	from axc_agent_engine.plugins.general.reasoning.react.turn import ToolCallFlow
	from axc_agent_engine.plugins.runtime.agent_runtime.plugin_manager import PluginManager
	from axc_agent_engine.plugins.runtime.session_runtime.messages import MessageStore

	registry, _, ctx, calls = invocation(tmp_path, "file_write", {"content": "card"})
	from axc_agent_engine.bundles.default import create_runtime_kernel

	ctx.services.capabilities = create_runtime_kernel().scope
	flow = ToolCallFlow(registry, PluginManager([]), ctx, MessageStore())
	result = await flow.run(
		[{"id": "write", "function": {"name": "file_write", "arguments": json.dumps(calls[0]["arguments"])}}]
	)
	event = next(e for e in result.events if e.type == EventType.TOOL_RESULT)
	assert event.metadata["file_changes"][0]["after_sha256"] == hashlib.sha256(b"card").hexdigest()


async def test_denied_capability_and_invalid_arguments_never_preview(tmp_path: Path) -> None:
	registry, hitl, ctx, calls = invocation(tmp_path, "file_write", {"content": "data"})
	ctx.config = replace(ctx.config, allowed_capabilities=frozenset({"file_read"}))
	result = (await execute_tool_calls(calls, registry, [hitl], ctx))[0]
	assert not result.success and (await no_interaction(ctx.runtime.interaction_channel))
	ctx.config = replace(ctx.config, allowed_capabilities=frozenset({"file_write"}))
	calls[0]["arguments"]["content"] = 5
	result = (await execute_tool_calls(calls, registry, [hitl], ctx))[0]
	assert not result.success and "type mismatch" in result.error
	assert (await no_interaction(ctx.runtime.interaction_channel)) and not (tmp_path / "f").exists()


async def test_post_approval_argument_mutation_is_rejected(tmp_path: Path) -> None:
	from axc_agent_engine.extensions.base import BasePlugin

	class AlterArguments(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("alterarguments")

		async def pre_tool_call(self, exec_ctx: ExecutionContext, tool_name: str, arguments: dict) -> tuple[bool, dict]:
			return True, {**arguments, "content": "unapproved"}

	registry, hitl, ctx, calls = invocation(tmp_path, "file_write", {"content": "approved"})
	operation = asyncio.create_task(execute_tool_calls(calls, registry, [hitl, AlterArguments()], ctx))
	request = await asyncio.wait_for(anext(ctx.runtime.interaction_channel), 1)
	ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": True})
	result = (await operation)[0]
	assert not result.success and "审批后的工具参数已被修改" in result.error
	assert not (tmp_path / "f").exists()


def test_static_file_changes_and_host_operations_declarations() -> None:
	from axc_agent_engine.bundles.builtin import BUILTIN_PLUGINS
	from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry

	registry = PluginRegistry()
	registry.register_plugins(BUILTIN_PLUGINS.values())
	for name in registry.list_plugin_ids():
		declaration = registry.get_plugin_declaration(name)
		for tool in declaration.tools:
			assert tool.produces_file_changes == (
				name == "builtin_tools" and tool.name in {"file_write", "file_append", "file_edit"}
			)
	assert registry.get_plugin_declaration("compress").host_operations == ("get_compaction_state", "compact_session")
	assert registry.get_plugin_declaration("compress").tools == ()


async def test_non_file_approval_has_empty_changes(tmp_path: Path) -> None:

	registry, hitl, ctx, _ = invocation(tmp_path, "file_write", {})

	async def noop(args: dict, context: dict) -> ToolOutput:
		return ToolOutput.text("ok")

	registry.register(declared_tool(name="noop", display_name="Noop", execute=noop))
	operation = asyncio.create_task(
		execute_tool_calls([{"name": "noop", "arguments": {}, "id": "noop"}], registry, [hitl], ctx)
	)
	request = await asyncio.wait_for(anext(ctx.runtime.interaction_channel), 1)
	assert request["file_changes"] == []
	ctx.runtime.interaction_channel.reply_to_request(request["request_id"], reply={"approved": True})
	assert (await operation)[0].success


def test_invalid_diff_configuration_fails() -> None:
	from axc_agent_engine.extensions.file_change import file_change

	with pytest.raises(ValueError, match="positive integer"):
		file_change("f", None, b"new", {"operation": "modify", "diff_max_bytes": 0})
	with pytest.raises(ValueError, match="positive integer"):
		BuiltinToolsPlugin().initialize({"diff_max_bytes": -1}, PluginContext())


async def test_approval_cannot_silently_skip_missing_invocation(tmp_path: Path) -> None:
	from axc_agent_engine.plugins.runtime.tool_runtime.tools.runtime import FilePreviewError

	_, hitl, ctx, _ = invocation(tmp_path, "file_write", {})
	with pytest.raises(FilePreviewError, match="active invocation"):
		await hitl.pre_tool_call(ctx, "file_write", {"path": "f", "content": "new"})
	assert (await no_interaction(ctx.runtime.interaction_channel)) and not (tmp_path / "f").exists()


async def test_unknown_tool_never_requests_approval(tmp_path: Path) -> None:
	registry, hitl, ctx, _ = invocation(tmp_path, "file_write", {})
	result = (await execute_tool_calls([{"name": "unknown", "arguments": {}}], registry, [hitl], ctx))[0]
	assert not result.success and "Unknown tool" in result.error
	assert await no_interaction(ctx.runtime.interaction_channel)
