"""Merged generation behavior keeps host authority and service boundaries. 合并生成行为保留宿主授权与服务边界。"""

import importlib
import json
import sqlite3
from contextlib import asynccontextmanager, closing

import pytest

from axc_agent_engine.host import AgentModels, NotFoundError, PluginRegistry, ReActPlugin, RunOptions, create_host
from axc_agent_engine.plugins.media.media_generation.host import (
	GENERATION,
	GENERATION_BATCHES,
	GenerationBatch,
	GenerationBatchPort,
	GenerationPort,
	GenerationProposal,
	GenerationRequest,
	GenerationService,
	MediaGenerationPlugin,
	SQLiteJobStore,
	generation_batches_plugin,
	generation_plugin,
)
from tests.docs.models import ScriptedModel, tool
from tests.video_workstation.conftest import FixtureProvider

REQUEST = GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")


@asynccontextmanager
async def generation(root, provider, *, missing=None):
	store = SQLiteJobStore(root / "jobs.db")
	service = GenerationService(store, {"fixture": provider}, budget=1000, currency="test")
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, MediaGenerationPlugin))
	plugins = {"jobs": generation_plugin(service), "batches": generation_batches_plugin(service)}
	host = create_host(
		plugin_registry=registry, runtime_plugins=tuple(p for key, p in plugins.items() if key != missing)
	)
	try:
		yield host, service
	finally:
		await host.close()
		store.close()


async def run_tools(
	host, root, calls, *, capabilities=("media_generation_read", "media_generation_write"), behavior="media_generation"
):
	path = root / "generation.yaml"
	path.write_text(
		f"name: generator\nruntime:\n  allowed_capabilities: {json.dumps(capabilities)}\n"
		f"plugins:\n  react: {{enabled: true}}\n  {behavior}: {{enabled: true}}\n"
	)
	model = ScriptedModel([[call] for call in calls] + ["done"])
	agent = await host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	assert await agent.run("Execute the requested generation operations", options=RunOptions(stream=False)) == "done"
	return model


async def test_quote_needs_host_authorization_and_one_behavior_runs_both_scopes(media_root):
	provider = FixtureProvider(media_root)
	async with generation(media_root, provider) as (host, service):
		model = await run_tools(host, media_root, [tool("media_generation_propose", REQUEST.model_dump(mode="json"))])
		proposal = GenerationProposal.model_validate_json(model.requests[-1][0][-1]["content"])
		with closing(sqlite3.connect(media_root / "jobs.db")) as db:
			assert db.execute("SELECT COUNT(*) FROM media_jobs").fetchone()[0] == 0
		assert provider.submissions == 0
		names = {item["function"]["name"] for item in model.requests[0][1]}
		assert names == {item.name for item in MediaGenerationPlugin.tool_declarations}
		assert len(names) == 9 and not any("authorize" in name for name in names)
		assert isinstance(host.capabilities.require(GENERATION), GenerationPort)
		assert isinstance(host.capabilities.require(GENERATION_BATCHES), GenerationBatchPort)
		batch: GenerationBatch = service.authorize_batch((proposal, proposal))
		await host.unload_agent("generator")
		await run_tools(
			host,
			media_root,
			[
				tool("media_generation_read", {"job_id": batch.job_ids[0]}),
				tool("media_generation_submit", {"job_id": batch.job_ids[0]}),
				tool("media_generation_inspect", {"job_id": batch.job_ids[0]}),
				tool("media_generation_refresh", {"job_id": batch.job_ids[0]}),
				tool("media_generation_batch_advance", {"batch_id": batch.id}),
				tool("media_generation_batch_read", {"batch_id": batch.id}),
			],
		)
		assert all(job.status == "succeeded" for job in service.read_batch(batch.id))
		assert provider.submissions == 2
		assert all((media_root / f"generated-{identifier}.mp4").stat().st_size > 0 for identifier in batch.job_ids)
		await host.close()
		assert service.read(batch.job_ids[0]).result.charged_cost == 80 and not model.closed
	async with generation(media_root, provider) as (host, service):
		await run_tools(host, media_root, [tool("media_generation_batch_advance", {"batch_id": batch.id})])
		assert tuple(job.id for job in service.read_batch(batch.id)) == batch.job_ids
		assert provider.submissions == 2


async def test_uncertain_batch_tool_stops_and_restart_uses_original_jobs(media_root):
	provider = FixtureProvider(media_root, uncertain=True)
	async with generation(media_root, provider) as (host, service):
		batch = service.authorize_batch((await service.propose(REQUEST),) * 2)
		with pytest.raises(TimeoutError, match="Provider accepted"):
			await run_tools(host, media_root, [tool("media_generation_batch_advance", {"batch_id": batch.id})])
		assert [job.status for job in service.read_batch(batch.id)] == ["submitting", "authorized"]
		assert provider.submissions == 1
	provider.uncertain = False
	async with generation(media_root, provider) as (host, service):
		await run_tools(host, media_root, [tool("media_generation_batch_advance", {"batch_id": batch.id})])
		assert [job.status for job in service.read_batch(batch.id)] == ["succeeded", "succeeded"]
		assert provider.submissions == 2


async def test_batch_cancellation_keeps_outputs_and_cost_receipts(media_root):
	provider = FixtureProvider(media_root, running=True)
	async with generation(media_root, provider) as (host, service):
		batch = service.authorize_batch((await service.propose(REQUEST),) * 2)
		await run_tools(
			host,
			media_root,
			[
				tool("media_generation_batch_advance", {"batch_id": batch.id}),
				tool("media_generation_batch_cancel", {"batch_id": batch.id}),
			],
		)
		assert [job.status for job in service.read_batch(batch.id)] == ["cancelled", "cancelled"]
		assert sum(job.result.charged_cost for job in service.read_batch(batch.id)) == 160
	async with generation(media_root, provider) as (host, service):
		model = await run_tools(host, media_root, [tool("media_generation_batch_read", {"batch_id": batch.id})])
		assert all(job["status"] == "cancelled" for job in json.loads(model.requests[-1][0][-1]["content"]))
		assert all((media_root / f"generated-{identifier}.mp4").exists() for identifier in batch.job_ids)


@pytest.mark.parametrize("missing", ["jobs", "batches"])
async def test_merged_behavior_requires_both_declared_services(tmp_path, missing):
	provider = FixtureProvider(tmp_path)
	async with generation(tmp_path, provider, missing=missing) as (host, service):
		with pytest.raises(ValueError, match="Missing or cyclic service dependencies.*media_generation"):
			await run_tools(host, tmp_path, [])
		assert provider.submissions == 0 and host.list_agents() == []
		assert (await service.propose(REQUEST)).request == REQUEST


async def test_removed_behavior_is_rejected_without_alias(tmp_path):
	with pytest.raises(ModuleNotFoundError):
		importlib.import_module("axc_agent_engine.plugins.media.media_generation_batches.host")
	async with generation(tmp_path, FixtureProvider(tmp_path)) as (host, service):
		with pytest.raises(NotFoundError, match="media_generation_batches.*not registered"):
			await run_tools(host, tmp_path, [], behavior="media_generation_batches")
		assert host.list_agents() == []
		assert (await service.propose(REQUEST)).request == REQUEST


@pytest.mark.parametrize("operation", ["submit", "batch_advance"])
async def test_read_only_agent_cannot_write_either_service(media_root, operation):
	provider = FixtureProvider(media_root)
	async with generation(media_root, provider) as (host, service):
		batch = service.authorize_batch((await service.propose(REQUEST),))
		arguments = {"job_id": batch.job_ids[0]} if operation == "submit" else {"batch_id": batch.id}
		model = await run_tools(
			host,
			media_root,
			[tool(f"media_generation_{operation}", arguments)],
			capabilities=("media_generation_read",),
		)
		assert "not allowed" in str(model.requests[-1][0][-1])
		assert provider.submissions == 0
		assert service.read(batch.job_ids[0]).status == "authorized"


async def test_single_job_cancel_uses_same_ledger_without_creating_media(media_root):
	provider = FixtureProvider(media_root)
	async with generation(media_root, provider) as (host, service):
		batch = service.authorize_batch((await service.propose(REQUEST),))
		await run_tools(host, media_root, [tool("media_generation_cancel", {"job_id": batch.job_ids[0]})])
		assert service.read_batch(batch.id)[0].status == "cancelled"
		assert provider.submissions == 0 and not list(media_root.glob("generated-*.mp4"))
