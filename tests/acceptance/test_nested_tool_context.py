"""Nested program calls preserve the parent invocation. 嵌套程序工具调用保留父调用上下文。"""

from axc_agent_engine.host import AgentModels, BuiltinToolsPlugin, ProgramResult, TracingPlugin, create_host
from tests.acceptance.test_execution_modes import answer
from tests.acceptance.test_task_delivery import DeliveryModel, tool
from tests.host import registry_with


async def test_zero_orchestration_timeout_preserves_nested_tool_tracing(tmp_path):
	class DirectExecutor:
		async def run(self, request, dispatch):
			rows = await dispatch([{"name": "file_read", "arguments": {"path": "input.txt"}}])
			assert rows[0]["success"]
			return ProgramResult("nested read completed", "", 0)

	(tmp_path / "input.txt").write_text("actual file contents")
	path = tmp_path / "agent.yaml"
	path.write_text(
		f"name: nested\nruntime:\n  strategy: ptc\n  workspace: {tmp_path}\n  step_timeout: 0\n"
		"  allowed_capabilities: [python_exec, file_read]\nplugins:\n  builtin_tools: {enabled: true, load: [file_read]}\n"
		"  tracing: {enabled: true, output: callback}\n"
	)
	spans = []
	host = create_host(
		plugin_registry=registry_with(BuiltinToolsPlugin, TracingPlugin),
		resources={"tracing.exporter": spans.append},
	)
	try:
		agent = await host.load_agent_template(path).instantiate(
			models=AgentModels(default=DeliveryModel([tool("run_code", {"code": "read"}), answer("done")])),
			mounts={"program.executor": DirectExecutor()},
		)
		assert await agent.run("read file") == "done"
	finally:
		await host.close()
	tool_spans = [span for span in spans if span["type"] == "tool_call"]
	assert {span["name"] for span in tool_spans} == {"run_code", "file_read"}
	assert all(span["success"] for span in tool_spans)
