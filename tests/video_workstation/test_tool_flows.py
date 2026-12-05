"""Execute tool bindings through Host with durable artifacts. 经宿主执行工具绑定并核对持久产物。"""

import json
from pathlib import Path

import pytest
import yaml

from axc_agent_engine.host import AgentModels, PluginRegistry, ProviderError, ReActPlugin, RunOptions
from axc_agent_engine.plugins.media.media_assets.host import MediaAssetsPlugin
from axc_agent_engine.plugins.media.media_processing.host import MediaProcessingPlugin
from axc_agent_engine.plugins.media.media_review.host import MediaReviewPlugin
from axc_agent_engine.plugins.media.media_transforms.host import MediaTransformsPlugin
from axc_agent_engine.plugins.media.media_workflow.host import MediaWorkflowPlugin
from axc_agent_engine.plugins.video.video_project.host import VideoProjectPlugin
from tests.docs.models import ScriptedModel, tool
from tests.video_workstation.suite import open_media_suite
from tests.video_workstation.test_production import storyboard
from tests.video_workstation.test_recipes import recipe

BEHAVIORS = (
	MediaAssetsPlugin,
	MediaProcessingPlugin,
	MediaReviewPlugin,
	MediaTransformsPlugin,
	MediaWorkflowPlugin,
	VideoProjectPlugin,
)


def registry():
	result = PluginRegistry()
	result.register_plugins((ReActPlugin, *BEHAVIORS))
	return result


async def operator(work, root):
	path = root / "operator.yaml"
	path.write_text(
		yaml.safe_dump(
			{
				"name": "operator",
				"runtime": {
					"allowed_capabilities": sorted(
						{declaration.capability for plugin in BEHAVIORS for declaration in plugin.tool_declarations}
					)
				},
				"plugins": {plugin.name: {"enabled": True} for plugin in (ReActPlugin, *BEHAVIORS)},
			}
		)
	)
	model = ScriptedModel([])
	agent = await work.host.load_agent_template(path).instantiate(models=AgentModels(default=model))
	return agent, model


async def invoke(operator, name, arguments):
	agent, model = operator
	model.replies.extend([[tool(name, arguments)], "done"])
	assert await agent.run(name, options=RunOptions(stream=False)) == "done"
	messages = model.requests[-1][0]
	return next(message["content"] for message in reversed(messages) if message["role"] == "tool")


async def test_asset_tools_preserve_files_and_reject_stale_edits(media_root):
	async with open_media_suite(media_root, registry=registry()) as work:
		op = await operator(work, media_root)
		asset = json.loads(
			await invoke(
				op,
				"media_assets_import",
				{"path": "source.mp4", "name": "clip", "kind": "video", "provenance": "host upload"},
			)
		)
		identifier = asset["id"]
		assert Path(asset["path"]).is_file()
		assert json.loads(await invoke(op, "media_assets_read", {"asset_id": identifier}))["sha256"] == asset["sha256"]
		assert json.loads(await invoke(op, "media_assets_search", {"query": "clip"}))[0]["id"] == identifier
		await invoke(op, "media_assets_pin", {"owner": "film/v1", "asset_ids": [identifier]})
		await invoke(
			op, "media_assets_update", {"asset_id": identifier, "expected_revision": 1, "changes": {"name": "renamed"}}
		)
		with pytest.raises(ProviderError, match="Asset revision changed"):
			await invoke(
				op,
				"media_assets_update",
				{"asset_id": identifier, "expected_revision": 1, "changes": {"name": "stale"}},
			)
		op[1].replies.clear()
		assert json.loads(await invoke(op, "media_assets_usage", {}))["used_bytes"] == asset["size"]
		await work.host.close()
		assert work.asset_store.read(identifier).name == "renamed" and Path(asset["path"]).is_file()


async def test_project_tools_revision_storyboard_and_restore(media_root):
	async with open_media_suite(media_root, registry=registry()) as work:
		op = await operator(work, media_root)
		await invoke(
			op, "video_project_save", {"project": storyboard().model_dump(mode="json"), "expected_revision": 0}
		)
		await invoke(
			op,
			"video_storyboard_edit",
			{"project_id": "film", "expected_revision": 1, "update": {"shot": {"prompt": "red"}}},
		)
		assert (
			json.loads(await invoke(op, "video_project_read", {"project_id": "film"}))["project"]["shots"][0]["prompt"]
			== "red"
		)
		assert len(json.loads(await invoke(op, "video_project_history", {"project_id": "film"}))) == 2
		await invoke(op, "video_project_restore", {"project_id": "film", "revision": 1, "expected_revision": 2})
		await work.host.close()
		assert work.projects.read("film").number == 3
		assert work.projects.read("film").project.shots[0].prompt == "blue"


async def test_recipe_tools_render_then_wait_for_authorization_and_cancel(media_root):
	async with open_media_suite(media_root, registry=registry()) as work:
		op = await operator(work, media_root)
		await invoke(op, "media_workflow_save", {"recipe": recipe().model_dump(mode="json"), "expected_revision": 0})
		assert json.loads(await invoke(op, "media_workflow_recipe", {"recipe_id": "reuse"}))["number"] == 1
		run = json.loads(
			await invoke(
				op,
				"media_workflow_start",
				{"recipe_id": "reuse", "revision": 1, "inputs": {"source": "source.mp4", "output": "trim.mp4"}},
			)
		)
		args = {"run_id": run["id"]}
		await invoke(op, "media_workflow_advance", args)
		await invoke(op, "media_workflow_advance", args)
		assert json.loads(await invoke(op, "media_workflow_read", args))["status"] == "awaiting_authorization"
		assert json.loads(await invoke(op, "media_workflow_pending_request", args))["provider"] == "fixture"
		await invoke(op, "media_workflow_cancel", args)
		assert work.workflow.read(run["id"]).status == "cancelled"
		assert (media_root / "trim.mp4").is_file()


async def test_processing_review_and_transform_tools_keep_originals(media_root):
	async with open_media_suite(media_root, registry=registry()) as work:
		op = await operator(work, media_root)
		before = json.loads(await invoke(op, "media_processing_probe", {"path": "source.mp4"}))
		await invoke(op, "media_processing_thumbnail", {"path": "source.mp4", "output": "still.png"})
		await invoke(op, "media_processing_extract_audio", {"path": "source.mp4", "output": "sound.wav"})
		await invoke(
			op, "media_image_process", {"path": "still.png", "output": "smaller.png", "width": 32, "height": 32}
		)
		await invoke(op, "media_video_preview", {"path": "source.mp4", "output": "preview.mp4"})
		report = json.loads(
			await invoke(op, "media_review_review", {"path": "source.mp4", "rules": {"width": 64, "height": 64}})
		)
		assert report["passed"] and report["media"]["sha256"] == before["sha256"]
		converted = json.loads(
			await invoke(
				op,
				"media_captions_convert",
				{
					"content": "1\n00:00:00,000 --> 00:00:00,500\nhello world\n",
					"input_format": "srt",
					"output_format": "vtt",
					"max_chars": 6,
				},
			)
		)
		assert "WEBVTT" in converted["formatted"] and len(converted["captions"]) == 2
		await work.host.close()
		assert (await work.processor.probe("source.mp4")).sha256 == before["sha256"]
		assert all((media_root / name).is_file() for name in ("still.png", "sound.wav", "smaller.png", "preview.mp4"))
