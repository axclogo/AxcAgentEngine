"""Assemble core production plugins through public Host APIs. 从公开宿主入口装配制作基础插件。"""

import json
import subprocess
import sys

import pytest

from axc_agent_engine.host import (
	AgentModels,
	PluginRegistry,
	ReActPlugin,
	RunOptions,
	RuntimeInitializationError,
	create_host,
)
from axc_agent_engine.plugins.media.media_generation.host import GenerationRequest, MediaGenerationPlugin
from axc_agent_engine.plugins.media.media_processing.host import MediaProcessingPlugin
from axc_agent_engine.plugins.media.media_review.host import MediaReviewPlugin, review_plugin
from axc_agent_engine.plugins.video.video_production.host import VideoProductionPlugin
from axc_agent_engine.plugins.video.video_project.host import VideoProjectPlugin
from tests.docs.models import ScriptedModel, tool
from tests.video_workstation.conftest import open_workstation
from tests.video_workstation.test_production import specification, storyboard

PLUGINS = (
	ReActPlugin,
	VideoProjectPlugin,
	MediaGenerationPlugin,
	MediaProcessingPlugin,
	MediaReviewPlugin,
	VideoProductionPlugin,
)


async def test_public_host_generates_renders_reviews_and_retains_host_resources(media_root):
	registry = PluginRegistry()
	registry.register_plugins(PLUGINS)
	async with open_workstation(media_root, registry=registry) as work:
		job = await work.generation.authorize(
			GenerationRequest(provider="fixture", model="test", kind="video", prompt="blue")
		)
		work.projects.save(storyboard(), 0)
		record = work.production.prepare(specification(jobs={"shot": job.id}))
		config = media_root / "agent.yaml"
		config.write_text(
			"name: director\nruntime:\n  allowed_capabilities: [video_production_write]\nplugins:\n"
			+ "".join(f"  {plugin.name}: {{enabled: true}}\n" for plugin in PLUGINS)
		)
		model = ScriptedModel([[tool("video_production_advance", {"production_id": record.id})], "candidate ready"])
		agent = await work.host.load_agent_template(config).instantiate(models=AgentModels(default=model))
		assert await agent.run("Produce the authorized film", options=RunOptions(stream=False)) == "candidate ready"
		result = work.production.read(record.id)
		assert result.status == "ready" and result.review.passed, model.requests[-1][0]
		assert result.review.media.sha256 == (await work.processor.probe("film.mp4")).sha256
		assert "semantic" not in result.review.checks
		assert work.provider.submissions == 1 and (media_root / "film.mp4").stat().st_size > 0
		assert json.loads(model.requests[-1][0][-1]["content"])["status"] == "ready"
		await work.host.close()
		assert work.projects.read("film").number == 1 and work.generation.read(job.id).status == "succeeded"
		assert work.productions.read(record.id).status == "ready" and not model.closed
		assert (await work.processor.probe("film.mp4")).has_video


async def test_nested_project_schema_executes_through_host_tool(media_root):
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, VideoProjectPlugin))
	async with open_workstation(media_root, registry=registry) as work:
		config = media_root / "agent.yaml"
		config.write_text(
			"name: editor\nruntime:\n  allowed_capabilities: [video_project_write]\nplugins:\n"
			"  react: {enabled: true}\n  video_project: {enabled: true}\n"
		)
		model = ScriptedModel(
			[
				[tool("video_project_save", {"project": storyboard().model_dump(mode="json"), "expected_revision": 0})],
				"saved",
			]
		)
		agent = await work.host.load_agent_template(config).instantiate(models=AgentModels(default=model))
		await agent.run("Save the storyboard", options=RunOptions(stream=False))
		assert work.projects.read("film").project == storyboard()


async def test_missing_runtime_dependency_fails_before_activation():
	with pytest.raises(RuntimeInitializationError) as error:
		create_host(runtime_plugins=(review_plugin(),))
	try:
		assert "media_review.runtime" in str(error.value)
	finally:
		await error.value.close()


def test_existing_host_import_does_not_load_optional_video_plugins():
	code = """
import asyncio, sys
from axc_agent_engine.host import create_host
async def main():
    host = create_host()
    await host.close()
asyncio.run(main())
assert not any(name.startswith(('axc_agent_engine.plugins.media', 'axc_agent_engine.plugins.video')) for name in sys.modules)
"""
	subprocess.run([sys.executable, "-c", code], check=True, capture_output=True, text=True)


async def test_agent_cancellation_removes_render_scratch_and_joins_ffmpeg(media_root):
	import asyncio

	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, MediaProcessingPlugin))
	async with open_workstation(media_root, registry=registry) as work:
		await work.processor.thumbnail("source.mp4", "still.png")
		config = media_root / "renderer.yaml"
		config.write_text(
			"name: renderer\nruntime:\n  allowed_capabilities: [media_processing_write]\nplugins:\n"
			"  react: {enabled: true}\n  media_processing: {enabled: true}\n"
		)
		spec = {
			"clips": [{"path": "still.png", "image": True, "duration": 3600}],
			"output": "unfinished.mp4",
			"width": 64,
			"height": 64,
			"fps": 10,
		}
		model = ScriptedModel([[tool("media_processing_render", {"spec": spec})]])
		agent = await work.host.load_agent_template(config).instantiate(models=AgentModels(default=model))
		entered = asyncio.Event()
		command = work.processor._command

		async def tracked_command(arguments):
			if "3600.0" in arguments:
				entered.set()
			return await command(arguments)

		work.processor._command = tracked_command
		operation = asyncio.create_task(agent.run("render", options=RunOptions(stream=False)))
		await asyncio.wait_for(entered.wait(), 5)
		await asyncio.sleep(0.02)
		operation.cancel()
		with pytest.raises(asyncio.CancelledError):
			await operation
		await work.host.close()
		assert not work.processor._processes
		assert not list(media_root.glob(".render-*")) and not (media_root / "unfinished.mp4").exists()
