"""Batch authority and reuse of the host-selected model. 批次授权与宿主已选模型复用。"""

import json

import pytest
from jsonschema.exceptions import ValidationError

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, RunOptions
from axc_agent_engine.plugins.media.media_generation.host import CatalogProvider, GenerationRequest, ModelCapability
from axc_agent_engine.plugins.video.video_creative.host import VideoCreativePlugin
from tests.docs.models import ScriptedModel, tool
from tests.video_workstation.conftest import FixtureProvider
from tests.video_workstation.suite import open_media_suite


def request(**changes):
	return GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue", **changes)


async def test_batch_atomic_budget_and_original_jobs_survive_restart(media_root):
	provider = FixtureProvider(media_root, uncertain=True)
	async with open_media_suite(media_root, provider=provider) as work:
		proposal = await work.generation.propose(request())
		assert provider.submissions == 0
		with pytest.raises(StateConflictError, match="budget"):
			work.generation.authorize_batch((proposal,) * 11)
		batch = work.generation.authorize_batch((proposal,) * 2)
		with pytest.raises(TimeoutError):
			await work.generation.advance_batch(batch.id)
		assert [job.status for job in work.generation.read_batch(batch.id)] == ["submitting", "authorized"]
	async with open_media_suite(media_root, provider=provider) as work:
		provider.uncertain = False
		jobs = await work.generation.advance_batch(batch.id)
		assert all(job.status == "succeeded" for job in jobs)
		assert tuple(job.id for job in jobs) == batch.job_ids and provider.submissions == 2
		assert await work.generation.advance_batch(batch.id) == jobs
		assert provider.submissions == 2


async def test_catalog_checks_roles_operations_and_parameters_before_charging(media_root):
	provider = FixtureProvider(media_root)
	catalog = CatalogProvider(
		provider,
		(
			ModelCapability(
				id="test",
				kinds=("video",),
				required_roles=("first_frame",),
				parameter_schema={
					"type": "object",
					"properties": {"seconds": {"type": "number", "maximum": 5}},
					"required": ["seconds"],
					"additionalProperties": False,
				},
			),
		),
	)
	with pytest.raises(ValueError, match="role"):
		await catalog.quote(request())
	with pytest.raises(ValidationError):
		await catalog.quote(
			request(references=("frame.png",), reference_roles={"first_frame": (0,)}, parameters={"seconds": 9})
		)
	with pytest.raises(ValueError, match="operation"):
		await catalog.quote(request(operation="upscale"))
	quote = await catalog.quote(
		request(references=("frame.png",), reference_roles={"first_frame": (0,)}, parameters={"seconds": 4})
	)
	assert quote.maximum_cost == 100 and provider.submissions == 0


async def test_creative_tool_uses_selected_model_and_preserves_caption_timing(media_root):
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, VideoCreativePlugin))
	async with open_media_suite(media_root, registry=registry) as work:
		config = media_root / "writer.yaml"
		config.write_text(
			"name: writer\nruntime:\n  allowed_capabilities: [video_creative_generate]\nplugins:\n"
			"  react: {enabled: true}\n  video_creative: {enabled: true}\n"
		)
		arguments = {
			"operation": "translate_captions",
			"instruction": "translate to Chinese",
			"captions": [{"start": 0.1, "end": 0.4, "text": "Hello"}],
		}
		model = ScriptedModel([[tool("video_creative_draft", arguments)], '{"translations": ["你好"]}', "draft ready"])
		agent = await work.host.load_agent_template(config).instantiate(models=AgentModels(default=model))
		await agent.run("Translate", options=RunOptions(stream=False))
		assert len(model.requests) == 3 and model.requests[1][1] is None
		payload = json.loads(model.requests[-1][0][-1]["content"])
		assert payload["captions"][0]["text"] == "你好"
		assert payload["captions"][0]["start"] == 0.1 and payload["captions"][0]["end"] == 0.4
		assert not model.closed


async def test_every_optional_behavior_registers_through_public_host(media_root):
	from axc_agent_engine.plugins.media.media_assets.host import MediaAssetsPlugin
	from axc_agent_engine.plugins.media.media_generation.host import MediaGenerationPlugin
	from axc_agent_engine.plugins.media.media_generation_batches.host import GenerationBatchesPlugin
	from axc_agent_engine.plugins.media.media_processing.host import MediaProcessingPlugin
	from axc_agent_engine.plugins.media.media_review.host import MediaReviewPlugin
	from axc_agent_engine.plugins.media.media_transforms.host import MediaTransformsPlugin
	from axc_agent_engine.plugins.media.media_workflow.host import MediaWorkflowPlugin
	from axc_agent_engine.plugins.video.video_production.host import VideoProductionPlugin
	from axc_agent_engine.plugins.video.video_project.host import VideoProjectPlugin

	plugins = (
		ReActPlugin,
		MediaAssetsPlugin,
		MediaGenerationPlugin,
		GenerationBatchesPlugin,
		MediaProcessingPlugin,
		MediaReviewPlugin,
		MediaTransformsPlugin,
		MediaWorkflowPlugin,
		VideoProductionPlugin,
		VideoProjectPlugin,
		VideoCreativePlugin,
	)
	registry = PluginRegistry()
	registry.register_plugins(plugins)
	async with open_media_suite(media_root, registry=registry) as work:
		capabilities = sorted({cap.name for plugin in plugins for cap in plugin.capability_declarations})
		config = media_root / "complete.yaml"
		config.write_text(
			"name: complete\nruntime:\n  allowed_capabilities: "
			+ json.dumps(capabilities)
			+ "\nplugins:\n"
			+ "".join(f"  {plugin.name}: {{enabled: true}}\n" for plugin in plugins)
		)
		model = ScriptedModel(["ready"])
		agent = await work.host.load_agent_template(config).instantiate(models=AgentModels(default=model))
		await agent.run("Inspect tools", options=RunOptions(stream=False))
		names = {item["function"]["name"] for item in model.requests[0][1]}
		assert {
			"media_export_bundle",
			"media_caption_file",
			"video_creative_draft",
			"media_generation_propose",
			"video_storyboard_edit",
		} <= names
		assert not any("authorize" in name for name in names)
