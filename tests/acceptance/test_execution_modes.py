"""Five public selections execute real work and retain lifecycle semantics. 五个公开选项真实执行并保留生命周期语义。"""

import asyncio
import json
import os

import pytest

from axc_agent_engine.extensions.events import EventType
from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse
from axc_agent_engine.host import (
	AgentModels,
	BuiltinToolsPlugin,
	CodeActPlugin,
	EOPlugin,
	LocalPythonProgramExecutor,
	ProgramExecutor,
	ProgramRequest,
	ProgramResult,
	PTCPlugin,
	create_host,
)
from tests.acceptance.test_task_delivery import DeliveryModel, tool
from tests.host import registry_with


def answer(text):
	return LLMResponse(message=LLMMessage(content=text))


async def load(host, root, mode, model, *, utility=None, extra="", allowed="[python_exec, file_read, file_write]"):
	path = root / "agent.yaml"
	path.write_text(
		f"name: mode\nruntime:\n  workspace: {root}\n  strategy: {mode}\n"
		f"  allowed_capabilities: {allowed}\n  max_rounds: 12\n  max_parallel_tool_calls: 1\n{extra}"
	)
	return await host.load_agent_template(path).instantiate(
		models=AgentModels(default=model, utility=utility),
		mounts={"program.executor": LocalPythonProgramExecutor()},
	)


@pytest.mark.parametrize("mode", ["react", "por", "eo", "codeact", "ptc"])
async def test_single_selection_composes_and_runs(tmp_path, mode):
	host = create_host()
	try:
		extra = "plugins:\n  por:\n    enabled: true\n    mode: auto\n" if mode == "por" else ""
		agent = await load(
			host,
			tmp_path,
			mode,
			DeliveryModel([answer("ok")]),
			utility=DeliveryModel([answer('{"passed":true,"feedback":"meets criteria"}')]),
			extra=extra,
		)
		assert agent.strategy_name == mode
		assert await agent.run("say ok") == "ok"
	finally:
		await host.close()


@pytest.mark.parametrize("mode,call", [("codeact", "execute_code"), ("ptc", "run_code")])
async def test_program_captures_native_and_subprocess_stdout(tmp_path, mode, call):
	code = (
		"import os, subprocess, sys\n"
		"os.write(1, '原生输出\\n'.encode())\n"
		"subprocess.run([sys.executable, '-c', \"print('child output')\"], check=True)\n"
		"print('Python output')\n"
	)

	def verify(messages):
		result = json.loads(next(m["content"] for m in messages if m["role"] == "tool"))
		assert result["exit_code"] == 0 and result["stderr"] == ""
		assert sorted(result["stdout"].splitlines()) == sorted(["原生输出", "child output", "Python output"])
		return answer("captured")

	host = create_host()
	try:
		agent = await load(host, tmp_path, mode, DeliveryModel([tool(call, {"code": code}), verify]))
		assert await agent.run("capture output") == "captured"
	finally:
		await host.close()


async def test_eo_revises_and_reports_evaluation(tmp_path):
	def corrected(messages):
		assert "use seven" in str(messages)
		return answer("7")

	host = create_host()
	try:
		agent = await load(
			host,
			tmp_path,
			"eo",
			DeliveryModel([answer("6"), corrected]),
			utility=DeliveryModel(
				[answer('{"passed":false,"feedback":"use seven"}'), answer('{"passed":true,"feedback":"correct"}')]
			),
		)
		events = [event async for event in agent.stream_run("answer seven")]
		assert events[-1].type == EventType.DONE and events[-1].content == "7"
		assert sum(event.content == "EO evaluation" for event in events) == 2
	finally:
		await host.close()


@pytest.mark.parametrize(
	"evaluation,pattern",
	[
		('{"passed":false,"feedback":"wrong"}', "budget exhausted"),
		('{"passed":"yes","feedback":"wrong"}', "passed:boolean"),
	],
)
async def test_eo_failure_is_not_completion(tmp_path, evaluation, pattern):
	host = create_host()
	try:
		agent = await load(
			host,
			tmp_path,
			"eo",
			DeliveryModel([answer("6")]),
			utility=DeliveryModel([answer(evaluation)]),
			extra="plugins:\n  eo:\n    enabled: true\n    max_evaluations: 1\n",
		)
		if "passed:boolean" in pattern:
			with pytest.raises(ValueError, match=pattern):
				await _collect(agent)
			return
		events = [event async for event in agent.stream_run("seven")]
		assert events[-1].type == EventType.ERROR and pattern in str(events[-1])
	finally:
		await host.close()


async def test_codeact_executes_and_repairs_python(tmp_path):
	host = create_host()
	try:

		def fix(messages):
			assert "ZeroDivisionError" in str(messages)
			return tool(
				"execute_code", {"code": "from pathlib import Path\nPath('result.txt').write_text(str(6*7))\nprint(42)"}
			)

		def done(messages):
			assert "42" in str(messages)
			return answer("calculated")

		agent = await load(
			host, tmp_path, "codeact", DeliveryModel([tool("execute_code", {"code": "print(1/0)"}), fix, done])
		)
		assert await agent.run("compute") == "calculated"
		assert (tmp_path / "result.txt").read_text() == "42"
	finally:
		await host.close()


async def test_ptc_nested_tools_use_pipeline_without_slot_deadlock(tmp_path):
	host = create_host(plugin_registry=registry_with(BuiltinToolsPlugin))
	(tmp_path / "source.txt").write_text("hello")
	try:
		code = (
			"r = tools.call('file_read', path='source.txt')\nassert r['success']\n"
			"results = tools.batch([{'name':'file_write','arguments':{'path':'out.txt','content':'done'}},"
			"{'name':'file_read','arguments':{'path':'out.txt'}}])\n"
			"assert all(r['success'] for r in results)\nprint('batch completed')"
		)
		agent = await load(
			host,
			tmp_path,
			"ptc",
			DeliveryModel([tool("run_code", {"code": code}), answer("done")]),
			extra="plugins:\n  builtin_tools:\n    enabled: true\n    load: [file_read, file_write]\n",
		)
		events = await asyncio.wait_for(_collect(agent), 10)
		assert events[-1].type == EventType.DONE
		assert (tmp_path / "out.txt").read_text() == "done"
		assert sum(event.type == EventType.TOOL_CALL for event in events) == 4
		assert any(event.metadata.get("file_changes") for event in events if event.type == EventType.TOOL_RESULT)
	finally:
		await host.close()


async def _collect(agent):
	return [event async for event in agent.stream_run("execute")]


async def test_ptc_denied_child_is_not_executed(tmp_path):
	host = create_host(plugin_registry=registry_with(BuiltinToolsPlugin))
	try:
		code = "r=tools.call('file_write',path='denied.txt',content='no')\nassert not r['success']\nprint(r['error'])"
		agent = await load(
			host,
			tmp_path,
			"ptc",
			DeliveryModel([tool("run_code", {"code": code}), answer("denied")]),
			extra="plugins:\n  builtin_tools:\n    enabled: true\n    load: [file_write]\n",
			allowed="[python_exec]",
		)
		assert await agent.run("execute") == "denied"
		assert not (tmp_path / "denied.txt").exists()
	finally:
		await host.close()


async def test_missing_program_resource_fails_at_assembly(tmp_path):
	host = create_host()
	try:
		path = tmp_path / "agent.yaml"
		path.write_text("name: mode\nruntime:\n  strategy: ptc\n")
		with pytest.raises(Exception, match="program.executor"):
			await host.load_agent_template(path).instantiate(models=AgentModels(default=DeliveryModel([])))
	finally:
		await host.close()


async def test_program_adapter_cancel_joins_child_and_leaves_host_resource_usable(tmp_path):
	executor = LocalPythonProgramExecutor()
	assert isinstance(executor, ProgramExecutor)

	async def dispatch(calls):
		return []

	code = "import os,time\nfrom pathlib import Path\nPath('pid').write_text(str(os.getpid()))\ntime.sleep(30)"
	task = asyncio.create_task(executor.run(ProgramRequest(code, str(tmp_path)), dispatch))
	async with asyncio.timeout(5):
		while not (tmp_path / "pid").exists():
			await asyncio.sleep(0.01)
	pid = int((tmp_path / "pid").read_text())
	task.cancel()
	with pytest.raises(asyncio.CancelledError):
		await task
	with pytest.raises(ProcessLookupError):
		os.kill(pid, 0)
	result = await executor.run(ProgramRequest("print(7)", str(tmp_path)), dispatch)
	assert result == ProgramResult("7\n", "", 0)


def test_five_plugins_have_distinct_published_descriptions():
	from axc_agent_engine.host import PORPlugin, ReActPlugin

	plugins = (ReActPlugin, PORPlugin, EOPlugin, CodeActPlugin, PTCPlugin)
	assert len({p.name for p in plugins}) == 5
	assert all("适合" in p.description and "侧重" in p.description for p in plugins)


async def test_default_registry_exposes_exactly_five_mode_descriptions():
	registry = registry_with()
	host = create_host(plugin_registry=registry)
	try:
		assert set(registry.list_plugin_ids()) == {"react", "por", "eo", "codeact", "ptc"}
		manifests = [registry.get_plugin_manifest(name) for name in registry.list_plugin_ids()]
		assert {manifest.name_en for manifest in manifests} == {"ReAct", "POR", "EO", "CodeAct", "PTC"}
		assert all("适合" in manifest.description and "侧重" in manifest.description for manifest in manifests)
	finally:
		await host.close()


@pytest.mark.parametrize("override", [None, {"plugins.eo.max_evaluations": 2}])
async def test_selected_mode_parameters_do_not_require_enabled_flag(tmp_path, override):
	host = create_host()
	try:
		path = tmp_path / "mode.yaml"
		path.write_text("name: choice\nruntime:\n  strategy: eo\nplugins:\n  eo:\n    criteria: answer seven\n")
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(
				default=DeliveryModel([answer("7")]),
				utility=DeliveryModel([answer('{"passed":true,"feedback":"correct"}')]),
			),
			overrides=override,
		)
		assert agent.strategy_name == "eo"
		assert await agent.run("seven") == "7"
	finally:
		await host.close()
