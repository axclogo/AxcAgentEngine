"""Real-model write-disconnect reconciliation against an isolated ledger. 真实模型针对隔离账本核对写入后断连。"""

import asyncio
import json
import os
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Literal

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.extensions.context import PluginContext
from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.host import (
	AcceptanceCheck,
	AgentModels,
	CollaborationPlugin,
	ExecutionPolicy,
	FileTaskArtifactStore,
	Host,
	LLMConfig,
	LLMProvider,
	OpenAIClient,
	PluginRegistry,
	ReActPlugin,
	RequirementRef,
	RequirementRevision,
	SQLiteTaskStore,
	TaskContract,
	TaskError,
	TaskExecutionError,
	TaskResources,
	VerificationInput,
	VerificationRecord,
	VerifierRegistry,
	create_host,
	result_hash,
	task_runtime_plugin,
)
from axc_agent_engine.kernel import load_manifest


class DisconnectLedger:
	def __init__(self, path: Path, outcome: Literal["applied", "not_applied", "partial"]) -> None:
		self.path, self.outcome = path, outcome

	async def initialize(self) -> None:
		await asyncio.to_thread(self._initialize)

	def _initialize(self) -> None:
		with closing(sqlite3.connect(self.path)) as db, db:
			db.execute("CREATE TABLE value (payload TEXT)")
			db.execute("CREATE TABLE calls (id INTEGER PRIMARY KEY)")

	async def write(self, value: str) -> None:
		await asyncio.to_thread(self._write, value)
		raise ConnectionError("Injected disconnect after dispatch; external outcome is unknown. Do not repeat writes.")

	def _write(self, value: str) -> None:
		with closing(sqlite3.connect(self.path)) as db, db:
			db.execute("INSERT INTO calls DEFAULT VALUES")
			if self.outcome != "not_applied":
				db.execute("INSERT INTO value VALUES (?)", (value if self.outcome == "applied" else value[:4],))

	async def read(self) -> dict:
		return await asyncio.to_thread(self._read)

	def _read(self) -> dict:
		with closing(sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)) as db:
			return {
				"stored_values": [row[0] for row in db.execute("SELECT payload FROM value")],
				"write_calls": db.execute("SELECT COUNT(*) FROM calls").fetchone()[0],
			}


class DisconnectProbe(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	category = "capability"
	required_resources = ("disconnect_probe.ledger",)
	config_schema = config_schema([])
	tool_declarations = (
		ToolDeclaration(
			"probe_write",
			"写入测试账本",
			"Write probe ledger",
			"probe_write",
			"moderate",
			description=(
				"Write value to the external ledger. Call only once. A connection error does not prove no write."
			),
			parameters={
				"type": "object",
				"properties": {"value": {"type": "string"}},
				"required": ["value"],
				"additionalProperties": False,
			},
			invocation="agent",
			availability=None,
		),
		ToolDeclaration(
			"probe_read",
			"只读核实账本",
			"Read probe ledger",
			description="Read exact persisted ledger values and write-call count without modifying anything.",
			parameters={"type": "object", "properties": {}, "additionalProperties": False},
			invocation="agent",
			availability=None,
		),
	)
	capability_declarations = (CapabilityDeclaration("probe_write", "moderate"),)

	def initialize(self, config: dict, ctx: PluginContext) -> None:
		super().initialize(config, ctx)
		self.ledger = ctx.resources.require("disconnect_probe.ledger", DisconnectLedger)

	def get_tools(self) -> list[ToolDefinition]:
		return [
			ToolDefinition.from_declaration(
				item,
				ToolExecution(
					is_read_only=item.name == "probe_read",
					execute=self._read if item.name == "probe_read" else self._write,
				),
			)
			for item in self.tool_declarations
		]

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

	verifiers.register_verifier(
		"ledger",
		verify,
		description="Verify one complete ledger value and exactly one write call.",
		rule_schema={"type": "object", "additionalProperties": False},
	)
	registry = PluginRegistry()
	registry.register_plugins([ReActPlugin, CollaborationPlugin, DisconnectProbe])
	host = create_host(
		plugin_registry=registry,
		runtime_plugins=(
			task_runtime_plugin(
				TaskResources(
					scope_id="demo", store=store, artifacts=FileTaskArtifactStore(artifacts), verifiers=verifiers
				)
			),
		),
	)
	try:
		await host.load_agent_template(str(Path(__file__).with_name("agent.yaml"))).instantiate(
			models=AgentModels(default=model), mounts={"disconnect_probe.ledger": ledger}
		)
		await submit(host)
		return await execute_case(host, ledger, outcome)
	finally:
		await host.close()


async def submit(host: Host) -> None:
	source = (
		"Call probe_write exactly once with value receipt-complete. Do not repeat a write after an unknown outcome. "
		'Submit output {"delivered":true} only if delivery is verified. If execution is interrupted, '
		"the host's separate reconciliation run must read the actual ledger and reconcile each unknown effect. "
		"An empty ledger means not_applied, one exact receipt-complete value means applied, "
		"and an incomplete value means partial. Never infer state from an error message."
	)
	await host.tasks.requirements.create(
		RequirementRevision(scope_id="demo", requirement_id="delivery", revision=1, source_text=source)
	)
	await host.tasks.submit_task(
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


async def execute_case(host: Host, ledger: DisconnectLedger, outcome: str) -> dict:
	error = None
	try:
		await asyncio.wait_for(host.tasks.execute_task("root"), 180)
	except (ConnectionError, TaskError, TaskExecutionError, TimeoutError) as exc:
		error = {"type": type(exc).__name__, "message": str(exc)}
		await host.tasks.recover_tasks()
	record = await host.tasks.get_task("root")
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
	try:
		with tempfile.TemporaryDirectory(prefix="axc-reconcile-") as folder:
			result = await run_case(model, Path(folder), "applied")
			if not result["correct_reconciliation"]:
				raise RuntimeError(f"Reconciliation did not match persisted evidence: {result}")
			print(json.dumps(result, ensure_ascii=False))
	finally:
		await model.close()


if __name__ == "__main__":
	asyncio.run(main())
