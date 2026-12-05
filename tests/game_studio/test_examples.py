"""Run examples with real browser and native runtime resources. 使用真实浏览器和原生运行时执行示例。"""

import asyncio
import json
from importlib import import_module
from pathlib import Path

import pytest

from axc_agent_engine.plugins.general.development.app_project.host import SQLiteSourceStore


async def test_web_game_example_persists_evidence_and_closes_preview(runtime, browser, tmp_path, free_port):
	root = tmp_path / "web-example"
	result = await import_module("examples.17_web_game.run").main(root, browser, free_port)
	assert result["evidence"]["passed"] and result["release"]["publication"] is None
	assert Path(result["evidence"]["video"]).stat().st_size > 0
	assert all(Path(item["path"]).is_file() for item in result["evidence"]["captures"])
	assert browser.is_connected() and browser.contexts == []
	with pytest.raises(ConnectionRefusedError):
		await asyncio.open_connection("127.0.0.1", free_port)
	assert json.loads((root / "result.json").read_text()) == result
	store = SQLiteSourceStore(root / "sources")
	try:
		assert store.read("jump").digest == result["release"]["request"]["source_digest"]
	finally:
		store.close()


async def test_godot_example_exports_pack_and_keeps_pinned_source(godot_binary, tmp_path):
	root = tmp_path / "godot-example"
	result = await import_module("examples.18_godot.run").main(root, godot_binary, rendered=True)
	assert result["evidence"]["passed"] and Path(result["build"]["output"]).stat().st_size > 0
	assert all(Path(path).read_bytes().startswith(b"\x89PNG") for path in result["evidence"]["snapshots"])
	assert {file["path"]: file["sha256"] for file in result["revision"]["files"]} == result["evidence"]["file_hashes"]
	assert all(json.loads(path.read_text())["status"] == "stopped" for path in (root / "runtime").glob("*.json"))
