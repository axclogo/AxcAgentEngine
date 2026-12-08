"""Resume, cancellation and independent task acceptance for new modes. 新模式的恢复、取消与独立任务验收。"""

import asyncio
import os
from pathlib import Path

import pytest

from axc_agent_engine.host import (
	AgentModels,
	BuiltinToolsPlugin,
	CodeActPlugin,
	EOPlugin,
	EventType,
	ExecutionCancelledError,
	GitWorktreeProvider,
	HostServices,
	InMemoryCheckpointStore,
	LocalPythonProgramExecutor,
	ProgramRequest,
	PTCPlugin,
	RunOptions,
	create_host,
)
from tests.acceptance.test_execution_modes import answer, load
from tests.acceptance.test_task_delivery import (
	DeliveryModel,
	candidate,
	compose,
	contract,
	repository_at,
	requirement,
	tool,
)


@pytest.mark.parametrize("mode,call", [("codeact", "execute_code"), ("ptc", "run_code")])
@pytest.mark.parametrize("count", [1, 2])
async def test_program_resume_after_host_restart_does_not_repeat_file_write(tmp_path, mode, call, count):
	store = InMemoryCheckpointStore()
	host = create_host(services=HostServices(checkpoint_store=store))
	code = "from pathlib import Path\np=Path('once')\np.write_text(p.read_text()+'x' if p.exists() else 'x')"
	response = tool(call, {"code": code})
	for _ in range(count - 1):
		response.message.tool_calls.extend(tool(call, {"code": code}).message.tool_calls)

	def resumed(messages):
		requests = [c["id"] for m in messages for c in m.get("tool_calls", [])]
		results = [m["tool_call_id"] for m in messages if m["role"] == "tool"]
		assert requests == results and len(results) == count
		return answer("resumed")

	try:
		agent = await load(host, tmp_path, mode, DeliveryModel([response]))
		stream = agent.stream_run("write once", options=RunOptions(run_id="resume"))
		async for event in stream:
			if event.type == EventType.TOOL_RESULT:
				break
		await stream.aclose()
		assert (tmp_path / "once").read_text() == "x" * count
	finally:
		await host.close()
	host = create_host(services=HostServices(checkpoint_store=store))
	try:
		agent = await load(host, tmp_path, mode, DeliveryModel([resumed]))
		assert await agent.resume_run("resume") == "resumed"
		assert (tmp_path / "once").read_text() == "x" * count
		assert (await store.find_latest_checkpoint("resume")).state["strategy"] == mode
	finally:
		await host.close()


async def test_eo_resume_keeps_committed_evaluation(tmp_path):
	store = InMemoryCheckpointStore()
	host = create_host(services=HostServices(checkpoint_store=store))
	try:
		agent = await load(
			host,
			tmp_path,
			"eo",
			DeliveryModel([answer("draft")]),
			utility=DeliveryModel([answer('{"passed":false,"feedback":"correct seven"}')]),
		)
		stream = agent.stream_run("seven", options=RunOptions(run_id="evaluation"))
		async for event in stream:
			if event.content == "EO evaluation":
				break
		await stream.aclose()
		checkpoint = await store.find_latest_checkpoint("evaluation")
		assert checkpoint.state["strategy_state"]["evaluations"] == 1
	finally:
		await host.close()
	host = create_host(services=HostServices(checkpoint_store=store))
	try:
		agent = await load(
			host,
			tmp_path,
			"eo",
			DeliveryModel([answer("7")]),
			utility=DeliveryModel([answer('{"passed":true,"feedback":"correct"}')]),
		)
		assert await agent.resume_run("evaluation") == "7"
		checkpoints = await store.list_checkpoints("evaluation")
		assert any(
			cp.state.get("strategy_state", {}).get("evaluations") == 2
			for cp in checkpoints
			if cp.state.get("strategy_state")
		)
	finally:
		await host.close()


async def test_program_preserves_multibyte_output_across_pipe_reads(tmp_path):
	async def dispatch(calls):
		raise AssertionError("No tool calls expected")

	code = "import sys\nprint('字'*4000, end='')\nsys.stderr.write('错'*4000)"
	result = await LocalPythonProgramExecutor().run(ProgramRequest(code, str(tmp_path)), dispatch)
	assert result.exit_code == 0
	assert result.stdout == "字" * 4000
	assert result.stderr == "错" * 4000


async def test_program_threaded_rpc_keeps_each_response_with_its_request(tmp_path):
	async def dispatch(calls):
		await asyncio.sleep(0)
		return [{"value": call["arguments"]["value"]} for call in calls]

	code = (
		"from concurrent.futures import ThreadPoolExecutor\n"
		"def invoke(value):\n"
		"    result = tools.call('echo', value=value)\n"
		"    assert result['value'] == value\n"
		"    return value\n"
		"with ThreadPoolExecutor(max_workers=8) as pool:\n"
		"    print(*pool.map(invoke, range(32)))\n"
	)
	result = await LocalPythonProgramExecutor().run(ProgramRequest(code, str(tmp_path)), dispatch)
	assert result.exit_code == 0 and result.stderr == ""
	assert sorted(map(int, result.stdout.split())) == list(range(32))


@pytest.mark.parametrize("mode,plugin", [("eo", EOPlugin), ("codeact", CodeActPlugin), ("ptc", PTCPlugin)])
async def test_new_modes_deliver_task_through_independent_verifier(tmp_path, mode, plugin):
	workspace = repository_at(tmp_path)
	(tmp_path / "worktrees").mkdir()
	provider = GitWorktreeProvider(
		tmp_path / "source",
		tmp_path / "worktrees",
		program_executor_factory=lambda contract, root: LocalPythonProgramExecutor(),
	)
	host, artifacts = await compose(tmp_path, workspace_provider=provider)
	host.plugin_registry.register_plugin(plugin)
	try:
		if mode == "eo":
			action = tool("file_write", {"path": "src/a.txt", "content": "2\n"})
		elif mode == "codeact":
			action = tool("execute_code", {"code": "from pathlib import Path\nPath('src/a.txt').write_text('2\\n')"})
		else:
			action = tool(
				"run_code", {"code": "r=tools.call('file_write',path='src/a.txt',content='2\\n')\nassert r['success']"}
			)
		path = tmp_path / "task.yaml"
		path.write_text(
			f"name: a\nruntime:\n  strategy: {mode}\n  allowed_capabilities: [file_write, python_exec]\n"
			"plugins:\n  builtin_tools:\n    enabled: true\n    load: [file_write]\n"
		)
		await host.load_agent_template(path).instantiate(
			models=AgentModels(default=DeliveryModel([action, candidate(2)])),
			mounts={"program.executor": LocalPythonProgramExecutor()},
		)
		await requirement(host.tasks)
		await host.tasks.submit_task(contract("a", workspace), "new-mode")
		record = await host.tasks.wait_task("a")
		assert record.status == "accepted"
		attempt = record.attempts[-1]
		assert attempt.verifications[0].passed
		assert Path(attempt.workspace.root, "src/a.txt").read_text() == "2\n"
		assert b"+2" in await artifacts.read(attempt.workspace.patch)
		await host.tasks.release_workspace("a", attempt_id=attempt.attempt_id)
		assert not Path(attempt.workspace.root).exists()
	finally:
		await host.close()


@pytest.mark.parametrize("mode", ["codeact", "ptc"])
async def test_host_close_cancels_program_and_reclaims_process(tmp_path, mode):
	host = create_host()
	call = "run_code" if mode == "ptc" else "execute_code"
	code = "import os,time\nfrom pathlib import Path\nPath('pid').write_text(str(os.getpid()))\ntime.sleep(30)"
	agent = await load(host, tmp_path, mode, DeliveryModel([tool(call, {"code": code})]))
	task = asyncio.create_task(agent.run("wait"))
	try:
		async with asyncio.timeout(5):
			while not (tmp_path / "pid").exists():
				await asyncio.sleep(0.01)
		pid = int((tmp_path / "pid").read_text())
		await host.close()
		with pytest.raises(ExecutionCancelledError):
			await task
		with pytest.raises(ProcessLookupError):
			os.kill(pid, 0)
	finally:
		await host.close()
		if not task.done():
			task.cancel()
			await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(
	"code,limit,pattern",
	[
		("print('x'*100)", 10, "max_output_bytes"),
		("import time;time.sleep(10)", 65536, "timeout"),
	],
)
async def test_program_resource_limits_fail_explicitly(tmp_path, code, limit, pattern):
	async def dispatch(calls):
		return []

	executor = LocalPythonProgramExecutor()
	if pattern == "timeout":
		with pytest.raises(TimeoutError):
			await executor.run(ProgramRequest(code, str(tmp_path), 0.05, limit), dispatch)
	else:
		with pytest.raises(ValueError, match=pattern):
			await executor.run(ProgramRequest(code, str(tmp_path), 1, limit), dispatch)


async def test_ptc_rejects_hidden_native_calls_and_recursive_sdk_calls(tmp_path):
	for response, pattern in [
		(tool("file_read", {"path": "any"}), "not exposed"),
		(tool("run_code", {"code": "tools.call('run_code',code='print(1)')"}), "unavailable"),
	]:
		host = create_host()
		host.plugin_registry.register_plugin(BuiltinToolsPlugin)
		try:
			agent = await load(
				host,
				tmp_path,
				"ptc",
				DeliveryModel([response]),
				extra="plugins:\n  builtin_tools:\n    enabled: true\n    load: [file_read]\n",
			)
			with pytest.raises(ValueError, match=pattern):
				await agent.run("execute")
		finally:
			await host.close()


@pytest.mark.parametrize("mode,call", [("codeact", "execute_code"), ("ptc", "run_code")])
async def test_program_round_budget_returns_error_terminal(tmp_path, mode, call):
	host = create_host()
	try:
		path = tmp_path / "budget.yaml"
		path.write_text(
			f"name: budget\nruntime:\n  strategy: {mode}\n  max_rounds: 1\n  allowed_capabilities: [python_exec]\n"
		)
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=DeliveryModel([tool(call, {"code": "print(1)"})])),
			mounts={"program.executor": LocalPythonProgramExecutor()},
		)
		events = [event async for event in agent.stream_run("compute")]
		assert events[-1].type == EventType.ERROR and "max rounds" in events[-1].content
	finally:
		await host.close()


async def test_ptc_subcall_budget_rejects_batch_before_writes(tmp_path):
	host = create_host()
	host.plugin_registry.register_plugin(BuiltinToolsPlugin)
	try:
		code = "tools.batch([{'name':'file_write','arguments':{'path':'out','content':'x'}}]*2)"
		agent = await load(
			host,
			tmp_path,
			"ptc",
			DeliveryModel([tool("run_code", {"code": code})]),
			extra="plugins:\n  ptc:\n    max_tool_calls: 1\n  builtin_tools:\n    enabled: true\n    load: [file_write]\n",
		)
		with pytest.raises(ValueError, match="max_tool_calls"):
			await agent.run("execute")
		assert not (tmp_path / "out").exists()
	finally:
		await host.close()


async def test_explicit_disabled_strategy_is_not_enabled_implicitly(tmp_path):
	from axc_agent_engine.host import PluginInitError

	host = create_host()
	try:
		with pytest.raises(PluginInitError, match="disabled"):
			await load(host, tmp_path, "eo", DeliveryModel([]), extra="plugins:\n  eo:\n    enabled: false\n")
	finally:
		await host.close()


async def test_ptc_cancellation_joins_active_child_tool(tmp_path):
	from axc_agent_engine.extensions.base import BasePlugin
	from axc_agent_engine.extensions.config_schema import config_schema as make_schema
	from axc_agent_engine.extensions.declarations import ToolDeclaration
	from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
	from axc_agent_engine.extensions.tool_output import ToolOutput
	from tests.manifests import behavior_manifest

	entered, cleaned = asyncio.Event(), asyncio.Event()

	class HeldPlugin(BasePlugin):
		category = "capability"
		manifest = behavior_manifest("held")
		config_schema = make_schema([])
		tool_declarations = (
			ToolDeclaration(
				"hold",
				"等待",
				"Hold",
				description="Wait until cancelled.",
				parameters={"type": "object", "properties": {}},
				invocation="agent",
				availability=None,
			),
		)

		def get_tools(self):
			async def hold(args, context):
				entered.set()
				try:
					await asyncio.Event().wait()
					return ToolOutput.text("done")
				finally:
					cleaned.set()

			return [
				ToolDefinition.from_declaration(
					self.tool_declarations[0], ToolExecution(execute=hold, is_read_only=True)
				)
			]

	host = create_host()
	host.plugin_registry.register_plugin(HeldPlugin)
	try:
		agent = await load(
			host,
			tmp_path,
			"ptc",
			DeliveryModel([tool("run_code", {"code": "tools.call('hold')"})]),
			extra="plugins:\n  held:\n    enabled: true\n",
		)
		run = asyncio.create_task(agent.run("wait"))
		await asyncio.wait_for(entered.wait(), 5)
		await host.close()
		with pytest.raises(ExecutionCancelledError):
			await run
		assert cleaned.is_set()
	finally:
		await host.close()


async def test_ptc_rejects_deferred_native_tool_configuration_before_model_call(tmp_path):
	host = create_host()
	host.plugin_registry.register_plugin(BuiltinToolsPlugin)
	model = DeliveryModel([])
	try:
		agent = await load(
			host,
			tmp_path,
			"ptc",
			model,
			extra="plugins:\n  builtin_tools:\n    enabled: true\n    load: [get_time]\n    defer: [file_read]\n",
		)
		with pytest.raises(ValueError, match="explicitly loaded"):
			await agent.run("execute")
		assert not model.started
	finally:
		await host.close()
