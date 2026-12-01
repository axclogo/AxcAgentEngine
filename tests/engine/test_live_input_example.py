"""The offline live-input example must reach real terminal outcomes. 离线插话示例必须达到实际终态。"""

import asyncio
import json
import runpy
from pathlib import Path

import pytest

from axc_agent_engine.extensions.schema import LLMMessage, LLMResponse

EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "09_live_input" / "run.py"


@pytest.mark.parametrize("mode", ["normal", "cancel", "fork"])
async def test_offline_example_reaches_expected_terminal_output(mode, capsys):
	example = runpy.run_path(str(EXAMPLE))
	await asyncio.wait_for(example["main"](cancel=mode == "cancel", fork=mode == "fork"), 5)
	lines = capsys.readouterr().out.splitlines()
	done = [line for line in lines if line.startswith("done ")]
	cancelled = [line for line in lines if line.startswith("cancelled ")]
	assert "accepted" in lines
	if mode == "cancel":
		assert len(cancelled) == 1 and done == []
	else:
		assert cancelled == []
		assert done[0] == "done 已按补充要求整理中文文档 ['only-zh']"
		assert len(done) == (2 if mode == "fork" else 1)
		if mode == "fork":
			assert any(line.startswith("fork ") for line in lines)
			assert done[1] == "done 已检查英文文档"


@pytest.mark.parametrize("fork", [False, True], ids=["parent-error", "fork-error"])
async def test_offline_example_does_not_swallow_observer_errors(fork, monkeypatch, capsys):
	example = runpy.run_path(str(EXAMPLE))
	model = example["DemoModel"]
	chat = model.chat

	async def invalid_observation(self, messages, tools=None, **options):
		prompt = messages[-1]["content"]
		if prompt.startswith("评估以下步骤的执行结果。") and (not fork or "检查英文" in prompt):
			return LLMResponse(message=LLMMessage(content=json.dumps({"goal": "wrong response", "steps": []})))
		return await chat(self, messages, tools=tools, **options)

	monkeypatch.setattr(model, "chat", invalid_observation)
	with pytest.raises(RuntimeError, match="StepObservation"):
		await asyncio.wait_for(example["main"](fork=fork), 5)
	lines = capsys.readouterr().out.splitlines()
	assert sum(line.startswith("done ") for line in lines) == (1 if fork else 0)
