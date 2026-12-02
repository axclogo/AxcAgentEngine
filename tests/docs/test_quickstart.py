"""Execute the published quickstart over a real local HTTP model. 通过真实本地 HTTP 模型运行公开快速开始。"""

import ast
import json
from importlib import import_module
from pathlib import Path

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import StreamingResponse

from axc_agent_engine.host import LLMConfig, OpenAIClient
from tests.acceptance.http_host import serve

ROOT = Path(__file__).resolve().parents[2]


def test_quickstart_is_thirty_annotated_lines_with_one_sdk_facade():
	code = (ROOT / "examples/00_quickstart/run.py").read_text()
	imports = [node.module for node in ast.walk(ast.parse(code)) if isinstance(node, ast.ImportFrom)]
	assert all(name == "axc_agent_engine.host" for name in imports if name.startswith("axc_agent_engine"))
	documented = (ROOT / "docs/GETTING_STARTED.md").read_text().split("```python\n", 1)[1].split("```", 1)[0]
	assert len(documented.splitlines()) <= 30
	assert all(
		"#" in line and any("\u4e00" <= letter <= "\u9fff" for letter in line) for line in documented.splitlines()
	)
	modules = [ast.parse(source) for source in (documented, code)]
	for module in modules:
		module.body = [node for node in module.body if not isinstance(node, (ast.Import, ast.ImportFrom))]
	assert ast.dump(modules[0]) == ast.dump(modules[1])


@pytest.mark.parametrize("source", ["published", "module"])
async def test_quickstart_runs_conversation_and_submits_task(monkeypatch, capsys, source):
	app, requests = FastAPI(), []

	@app.post("/v1/chat/completions")
	async def completion(request: Request):
		payload = await request.json()
		requests.append(payload)
		choice = {
			"index": 0,
			"message": {"role": "assistant", "content": "你好，快速开始已运行。"},
			"finish_reason": "stop",
		}
		if not payload.get("stream"):
			return {"choices": [choice], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}
		chunk = {"choices": [{"index": 0, "delta": {"content": choice["message"]["content"]}, "finish_reason": "stop"}]}
		return StreamingResponse(
			iter([f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"]), media_type="text/event-stream"
		)

	monkeypatch.chdir(ROOT / "examples/00_quickstart")
	async with serve(app) as url:
		model = OpenAIClient(LLMConfig(url + "/v1", "local-test-key", "controlled"))
		if source == "module":
			main = import_module("examples.00_quickstart.run").main
		else:
			code = (ROOT / "docs/GETTING_STARTED.md").read_text().split("```python\n", 1)[1].split("```", 1)[0]
			namespace = {"__name__": "published_quickstart"}
			exec(compile(code, "docs/GETTING_STARTED.md", "exec"), namespace)  # noqa: S102 — Execute our checked-in guide. 执行仓库指南。
			main = namespace["main"]
		await main(model)
	assert len(requests) == 1
	assert "你好，快速开始已运行。\nready\n" == capsys.readouterr().out
