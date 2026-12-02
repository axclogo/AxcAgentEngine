"""Exercise the example's real ledger and model-visible evidence protocol. 验证示例真实账本和模型可见证据协议。"""

import json
from importlib import import_module

import pytest

from axc_agent_engine.host import LLMMessage, LLMResponse
from tests.docs.models import ScriptedModel, tool


class LedgerModel(ScriptedModel):
	def __init__(self, outcome):
		super().__init__([])
		self.outcome = outcome

	async def chat(self, messages, tools=None, **options):
		self.requests.append((messages, tools, options))
		names = {item["function"]["name"] for item in tools}
		if "probe_write" in names:
			call = tool("probe_write", {"value": "receipt-complete"}, "write-once")
		elif not any(message["role"] == "tool" for message in messages):
			call = tool("probe_read", {}, "ledger-read")
		else:
			call = self.reconcile(messages)
		return LLMResponse(message=LLMMessage(tool_calls=[call]))

	def reconcile(self, messages):
		prompt = next(message["content"] for message in messages if "Investigate the blocked root task" in str(message))
		payload = json.JSONDecoder().raw_decode(prompt[prompt.index('{"') :])[0]
		receipt = json.loads(next(message["content"] for message in reversed(messages) if message["role"] == "tool"))
		self.receipt = receipt
		proposal = {
			"task_id": "root",
			"expected_version": payload["task"]["state_version"],
			"resolution": "safe_to_retry" if self.outcome == "not_applied" else "stop_with_known_effects",
			"evidence": [
				{"tool_call_id": "ledger-read", "finding": "Observed persisted ledger contents and write count"}
			],
			"effects": [{"effect_id": payload["task"]["unknown_writes"][0]["effect_id"], "observed": self.outcome}],
		}
		return tool("reconcile_task", proposal, "reconcile")


@pytest.mark.parametrize("outcome", ["applied", "not_applied", "partial"])
async def test_ledger_example_checks_real_effects(tmp_path, outcome):
	model = LedgerModel(outcome)
	result = await import_module("examples.11_task_reconciliation.run").run_case(model, tmp_path, outcome)
	assert result["correct_reconciliation"], (result, model.requests[-1], getattr(model, "receipt", None))
	assert result["actual"]["write_calls"] == 1
	assert result["observed"] == [outcome]


async def test_ledger_closes_connections_after_write_disconnect(tmp_path, monkeypatch):
	import sqlite3

	module = import_module("examples.11_task_reconciliation.run")
	connect, connections = sqlite3.connect, []

	def tracked_connect(*args, **kwargs):
		connection = connect(*args, check_same_thread=False, **kwargs)
		connections.append(connection)
		return connection

	monkeypatch.setattr(module.sqlite3, "connect", tracked_connect)
	ledger = module.DisconnectLedger(tmp_path / "ledger.db", "applied")
	await ledger.initialize()
	with pytest.raises(ConnectionError):
		await ledger.write("durable")
	assert await ledger.read() == {"stored_values": ["durable"], "write_calls": 1}
	assert len(connections) == 3
	for connection in connections:
		with pytest.raises(sqlite3.ProgrammingError, match="closed"):
			connection.execute("SELECT 1")
