"""Check published calls against removed APIs and async construction. 检查文档中的旧入口与异步构造。"""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
OLD_METHODS = {
	"agent": {
		"chat",
		"chat_with_messages",
		"stream",
		"stream_with_messages",
		"resume",
		"resume_stream",
		"stream_resume",
	},
	"host": {"compact_session", "get_compaction_state", "call_host_operation"},
	"requirements": {"get", "create_revision", "revise_revision"},
	"tasks": {
		"submit",
		"submit_many",
		"execute",
		"execute_many",
		"get",
		"events",
		"wait",
		"cancel",
		"resolve",
		"recover",
		"serve",
	},
}
REMOVED_CALLS = {"create_agent_host", "instantiate_async"}
REMOVED_NAMES = REMOVED_CALLS | {
	"resume_stream",
	"stream_resume",
	"create_revision",
	"revise_revision",
	"chat_with_messages",
	"stream_with_messages",
}
SCHEDULERS = {"create_task", "ensure_future", "gather"}


def _documents():
	paths = set(ROOT.glob("*.md"))
	for directory in ("docs", "examples", "axc_agent_engine"):
		paths.update((ROOT / directory).rglob("*.md"))
	return sorted(path for path in paths if path.name not in {"MIGRATION.md", "CHANGELOG.md"})


def _check_python_calls(source, location):
	"""Inspect actual calls without confusing model.chat with Agent.chat. 检查实际调用，区分模型与 Agent。"""
	tree = ast.parse(source)
	parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
	for node in ast.walk(tree):
		if not isinstance(node, ast.Call):
			continue
		name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
		assert name not in REMOVED_CALLS, (location, node.lineno, name)
		if not isinstance(node.func, ast.Attribute):
			continue
		receiver = ast.unparse(node.func.value).rsplit(".", 1)[-1].lower()
		assert name not in OLD_METHODS.get(receiver, set()), (location, node.lineno, receiver, name)
		if name != "instantiate":
			continue
		parent = parents[node]
		if isinstance(parent, ast.Await):
			continue
		if isinstance(parent, ast.Call) and node in parent.args:
			scheduler = ast.unparse(parent.func).rsplit(".", 1)[-1]
			if scheduler in SCHEDULERS:
				continue
		raise AssertionError((location, node.lineno, "instantiate must be awaited or explicitly scheduled"))


def _check_current_names(text, location):
	"""Reject unambiguous old names in prose as well as calls. 同时拒绝正文和调用中无歧义的旧名称。"""
	assert re.search(rf"\b(?:{'|'.join(sorted(REMOVED_NAMES))})\b", text) is None, location
	for receiver, methods in OLD_METHODS.items():
		pattern = rf"\b{receiver}\.(?:{'|'.join(sorted(methods))})\s*\("
		assert re.search(pattern, text, re.IGNORECASE) is None, (location, pattern)


def test_published_python_calls_use_current_async_api():
	for path in _documents():
		text = path.read_text()
		_check_current_names(text, path)
		for match in re.finditer(r"^```(?:python|py)\s*\n(.*?)^```", text, re.MULTILINE | re.DOTALL):
			_check_python_calls(match.group(1), f"{path.relative_to(ROOT)}:{text[: match.start()].count(chr(10)) + 1}")


def test_removed_name_in_prose_is_rejected_without_banning_model_or_current_methods():
	with pytest.raises(AssertionError):
		_check_current_names("later `stream`, `resume_stream`, and `fork_run` call.", "original API prose")
	_check_current_names("Model `chat` / `stream`; Agent `stream_resume_run`.", "current names")


@pytest.mark.parametrize(
	"source", ["template.instantiate(models=models)", "agent.resume_stream('r')", "requirements.get('R1')"]
)
def test_removed_calls_and_unconsumed_instantiation_are_rejected(source):
	with pytest.raises(AssertionError):
		_check_python_calls(source, "regression")


@pytest.mark.parametrize(
	"source",
	[
		"agent = await host.load_agent_template('agent.yaml').instantiate(models=models)",
		"pending = asyncio.create_task(template.instantiate(models=models))\nagent = await pending",
		"reply = await model.chat(messages)\nevents = model.stream(messages)",
	],
)
def test_awaited_scheduled_and_model_calls_remain_valid(source):
	_check_python_calls(source, "valid example")
