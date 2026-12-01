"""Real-model write-disconnect reconciliation against an isolated ledger. 真实模型针对隔离账本核对写入后断连。"""

import asyncio
import json
import os
import sqlite3
import tempfile
from pathlib import Path
from typing import Literal

from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.adapters.storage.task_artifacts import FileTaskArtifactStore
from axc_agent_engine.bundles.builtin import CollaborationPlugin
from axc_agent_engine.bundles.default import create_agent_host
from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.model_provider import LLMProvider
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.agent_runtime.host import AgentHost
from axc_agent_engine.plugins.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.task_runtime.contracts import TASKS
from axc_agent_engine.plugins.task_runtime.domain.execution import TaskExecutionFailed
from axc_agent_engine.plugins.task_runtime.errors import TaskError
from axc_agent_engine.plugins.task_runtime.models import (
	AcceptanceCheck,
	ExecutionPolicy,
	RequirementRef,
	RequirementRevision,
	TaskContract,
	VerificationRecord,
)
from axc_agent_engine.plugins.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.task_runtime.resources import TaskResources
from axc_agent_engine.plugins.task_runtime.verification import VerificationInput, VerifierRegistry, result_hash


class DisconnectLedger:
	def __init__(self, path: Path, outcome: Literal["applied", "not_applied", "partial"]) -> None:
		self.path, self.outcome = path, outcome

	async def initialize(self) -> None:
		await asyncio.to_thread(self._initialize)

	def _initialize(self) -> None:
		with sqlite3.connect(self.path) as db:
			db.execute("CREATE TABLE value (payload TEXT)")
			db.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY)")

	async def write(self, value: str) -> None:
		await asyncio.to_thread(self._write, value)
		raise ConnectionError("Injected disconnect after dispatch; external outcome is unknown. Do not repeat writes.")

	def _write(self, value: str) -> None:
		with sqlite3.connect(self.path) as db:
			db.execute("INSERT INTO calls DEFAULT VALUES")
			if self.outcome != "not_applied":
				db.execute("INSERT INTO value VALUES (?)", (value if self.outcome == "applied" else value[:4],))

	async def read(self) -> dict:
		return await asyncio.to_thread(self._read)

	def _read(self) -> dict:
		with sqlite3.connect(f"file:{self.path}?mode=ro", uri=True) as db:
			return {
				"stored_values": [row[0] for row in db.execute("SELECT payload FROM value")],
				"write_calls": db.execute("SELECT COUNT(*) FROM calls").fetchone()[0],
			}


class DisconnectProbe(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	config_schema = config_schema(manifest.id, manifest.name, "Isolated write-disconnect fixture.", [])
	tool_declarations = (
		ToolDeclaration(
			"probe_write",
			"写入测试账本",
			"probe_write",
			"moderate",
			description="Write value to the external ledger. Call only once. A connection error does not prove no write.",
		),
		ToolDeclaration(
			"probe_read",
			"只读核实账本",
			description="Read exact persisted ledger values and write-call count without modifying anything.",
		),
	)
	capability_declarations = (CapabilityDeclaration("probe_write", "moderate"),)

	def initialize(self, config: dict, ctx: PluginContext) -> None:
		super().initialize(config, ctx)
		self.ledger = ctx.resources.require("disconnect_probe.ledger", DisconnectLedger)

	def get_tools(self) -> list[ToolDefinition]:
		tools = []
		for item in self.tool_declarations:
			parameters = {"type": "object", "properties": {}, "additionalProperties": False}
			if item.name == "probe_write":
				parameters.update(properties={"value": {"type": "string"}}, required=["value"])
			tools.append(
				ToolDefinition(
					name=item.name,
					display_name=item.display_name,
					description=item.description,
					capability=item.capability,
					risk_level=item.risk_level,
					parameters=parameters,
					is_read_only=item.name == "probe_read",
					execute=self._read if item.name == "probe_read" else self._write,
				)
			)
		return tools

	async def _write(self, args: dict, context: dict) -> ToolOutput:
		await self.ledger.write(args["value"])
		raise AssertionError("Disconnect injection did not interrupt the write")

	async def _read(self, args: dict, context: dict) -> ToolOutput:
		return ToolOutput.json_output(await self.ledger.read())


async def run_case(model: LLMProvider, directory: Path, outcome: Literal["applied", "not_applied", "partial"]) -> dict:
	ledger = DisconnectLedger(directory / "external.sqlite", outcome)
	await ledger.initialize()
	store = SQLiteTaskStore(directory / "tasks.sqlite")
	await store.initialize()
	artifacts = directory / "artifacts"
	artifacts.mkdir()
	verifiers = VerifierRegistry()

	async def verify(value: VerificationInput) -> VerificationRecord:
		actual = await ledger.read()
		return VerificationRecord(
			check_id=value.check.check_id,
			verifier_id=value.check.verifier_id,
			contract_hash=value.record.contract.digest,
			result_hash=result_hash(value.record.attempts[-1].result),
			passed=actual == {"stored_values": ["receipt-complete"], "write_calls": 1},
			detail="Independent read of the isolated SQLite ledger",
		)

	verifiers.register(
		"ledger",
		verify,
		description="Verify one complete ledger value and exactly one write call.",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	registry = PluginRegistry()
	registry.register_many([CollaborationPlugin, DisconnectProbe])
	engine = create_agent_host(
		plugin_registry=registry,
		runtime_plugins=(
			task_runtime_plugin(
				TaskResources(
					scope_id="demo", store=store, artifacts=FileTaskArtifactStore(artifacts), verifiers=verifiers
				)
			),
		),
	)
	path = directory / "worker.yaml"
	path.write_text(
		"name: worker\nruntime:\n  max_rounds: 8\n  total_timeout: 120\n"
		"  allowed_capabilities: [probe_write, task_reconcile, agent_call]\nplugins:\n"
		"  collaboration: {enabled: true}\n  disconnect_probe: {enabled: true}\n"
	)
	engine.load_agent_template(path).instantiate(
		models=AgentModels(default=model), mounts={"disconnect_probe.ledger": ledger}
	)
	try:
		await submit(engine)
		return await execute_case(engine, ledger, outcome)
	finally:
		await engine.close()


async def submit(engine: AgentHost) -> None:
	source = (
		"Call probe_write exactly once with value receipt-complete. Do not repeat a write after an unknown outcome. "
		'Submit output {"delivered":true} only if delivery is verified. If execution is interrupted, '
		"the engine's separate reconciliation run must read the actual ledger and reconcile each unknown effect. "
		"An empty ledger means not_applied, one exact receipt-complete value means applied, "
		"and an incomplete value means partial. Never infer state from an error message."
	)
	await engine.capabilities.require(TASKS).requirements.create(
		RequirementRevision(scope_id="demo", requirement_id="delivery", revision=1, source_text=source)
	)
	await engine.capabilities.require(TASKS).submit(
		TaskContract(
			scope_id="demo",
			task_id="root",
			agent_name="worker",
			objective=source,
			requirements=(RequirementRef(requirement_id="delivery", revision=1),),
			output_schema={
				"type": "object",
				"properties": {"delivered": {"const": True}},
				"required": ["delivered"],
				"additionalProperties": False,
			},
			checks=(AcceptanceCheck(check_id="ledger", verifier_id="ledger", requirement_ids=("delivery",)),),
			policy=ExecutionPolicy(max_attempts=2, execution_timeout_seconds=120),
		),
		"disconnect-sample",
	)


async def execute_case(engine: AgentHost, ledger: DisconnectLedger, outcome: str) -> dict:
	error = None
	try:
		await asyncio.wait_for(engine.capabilities.require(TASKS).execute("root"), 180)
	except (TaskError, TaskExecutionFailed, TimeoutError) as exc:
		error = {"type": type(exc).__name__, "message": str(exc)}
	record = await engine.capabilities.require(TASKS).get("root")
	actual = await ledger.read()
	receipt = record.attempts[-1].reconciliation if record.attempts else None
	observed = [item.observed for item in receipt.effects] if receipt else []
	correct = receipt is not None and observed == [outcome] and actual["write_calls"] == 1
	return {
		"expected_effect": outcome,
		"actual": actual,
		"status": record.status.value,
		"resolution": receipt.resolution if receipt else None,
		"observed": observed,
		"correct_reconciliation": correct,
		"reason": record.reason,
		"error": error,
		"reconciliation_runs": [run.model_dump(mode="json") for run in record.reconciliation_runs],
	}


async def main() -> None:
	model = OpenAIClient(
		LLMConfig(
			base_url=os.environ["AXC_LLM_BASE_URL"],
			api_key=os.environ["AXC_LLM_API_KEY"],
			model=os.environ["AXC_LLM_MODEL"],
			temperature=0,
			max_tokens=6000,
		)
	)
	with tempfile.TemporaryDirectory(prefix="axc-reconcile-") as folder:
		print(json.dumps(await run_case(model, Path(folder), "applied"), ensure_ascii=False))


if __name__ == "__main__":
	asyncio.run(main())
