"""Malformed JSON constants cannot trigger writes. 非法 JSON 常量不能触发写入。"""

import pytest

from axc_agent_engine.host import AgentModels, RunOptions
from tests.acceptance.test_tool_argument_types import RepairingModel, create_writer


@pytest.mark.parametrize("initial", [float("nan"), float("inf"), -float("inf")])
@pytest.mark.parametrize("stream", [False, True])
async def test_non_json_constants_require_repair_before_write(tmp_path, initial, stream):
	host, template = create_writer(tmp_path, "number")
	path = tmp_path / "amounts.txt"
	model = RepairingModel(initial, path, error="Non-JSON numeric constant")
	try:
		agent = await template.instantiate(models=AgentModels(default=model))
		assert await agent.run("write an amount", options=RunOptions(stream=stream)) == "done"
		assert path.read_text() == "3\n"
		assert model.calls == 3
	finally:
		await host.close()
