"""Human/Agent editing, production and recovery via public APIs. 公开接口的人机编辑、制作与恢复验收。"""

import asyncio
import json

import pytest

from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, RunOptions, StateConflictError, create_host
from axc_agent_engine.plugins.video.video_editing.host import VideoEditingPlugin
from axc_agent_engine.plugins.video.video_production.host import ProductionSpec
from axc_agent_engine.plugins.video.video_project.host import (
	EDITING,
	PROJECTS,
	Annotation,
	Character,
	Project,
	ProjectPort,
	Revision,
	SQLiteProjectStore,
	project_editing_plugin,
	project_plugin,
)
from tests.docs.models import ScriptedModel, tool
from tests.video_workstation.suite import open_media_suite
from tests.video_workstation.test_editing_protocol import command, project, replace


def registry():
	result = PluginRegistry()
	result.register_plugins((ReActPlugin, VideoEditingPlugin))
	return result


async def test_public_project_entities_and_independent_service_entries(tmp_path):
	store = SQLiteProjectStore(tmp_path / "project.db")
	host = create_host(runtime_plugins=(project_plugin(store), project_editing_plugin(store)))
	try:
		projects = host.capabilities.require(PROJECTS)
		assert isinstance(projects, ProjectPort)
		payload = project().model_dump(mode="json")
		payload["characters"] = [Character(id="hero", name="Hero", references=("source",)).model_dump()]
		payload["annotations"] = [Annotation(id="note", asset_id="source", text="Trim here").model_dump()]
		revision = projects.save(Project.model_validate(payload), 0)
		assert isinstance(revision, Revision)
		assert revision.project.annotations[0].text == "Trim here"
		assert host.capabilities.require(EDITING).edit_state("film").current == revision
	finally:
		await host.close()
		assert store.read("film").number == 1
		store.close()


async def seed(work):
	info = await work.processor.probe("source.mp4")
	payload = project().model_dump(mode="json")
	payload["assets"][0]["sha256"] = info.sha256
	work.projects.save(Project.model_validate(payload), 0)
	return info.sha256


async def agent(work, root, model):
	path = root / "editor.yaml"
	path.write_text(
		"name: editor\nruntime:\n  allowed_capabilities: [video_project_read, video_project_write]\n"
		"plugins:\n  react: {enabled: true}\n  video_editing: {enabled: true}\n"
	)
	return await work.host.load_agent_template(path).instantiate(models=AgentModels(default=model))


async def render(work, revision):
	record = work.production.prepare(
		ProductionSpec(
			project_id="film",
			project_revision=revision,
			output="edited.mp4",
			width=64,
			height=64,
			fps=10,
		)
	)
	record = await work.production.advance(record.id)
	assert record.status == "ready" and record.review.passed
	assert record.project.number == revision and record.media.duration == pytest.approx(1, abs=0.025)
	assert record.render.timeline.clips[0].volume == 0
	assert record.render.timeline.clips[0].track_id == "V2"
	return record.id


async def test_agent_human_shared_protocol_renders_and_recovers(media_root):
	request = command(
		"agent-edit",
		1,
		[
			replace("/edit_timeline/clips/0/source_start", 0.1),
			replace("/edit_timeline/clips/0/duration", 0.2),
			replace("/edit_timeline/clips/0/start", 0.2),
			replace("/edit_timeline/clips/0/track_id", "V2"),
			replace("/edit_timeline/clips/0/volume", 0),
		],
		actor="agent:editor",
	)
	model = ScriptedModel(
		[
			[tool("video_editing_protocol", {})],
			[tool("video_editing_state", {"project_id": "film"})],
			[tool("video_editing_apply", request.model_dump(mode="json", by_alias=True))],
			[tool("video_editing_history", {"project_id": "film"})],
			"edited",
		]
	)
	async with open_media_suite(media_root, registry=registry()) as work:
		hash_before = await seed(work)
		editor = await agent(work, media_root, model)
		assert await editor.run("Trim, mute and place on V2", options=RunOptions(stream=False)) == "edited"
		service = work.host.capabilities.require(EDITING)
		assert service.edit_state("film").current.number == 2
		assert json.loads(model.requests[-1][0][-1]["content"])[0]["command_id"] == "agent-edit"
		service.edit(command("human-title", 2, [replace("/title", "My film")]))
		with pytest.raises(StateConflictError):
			service.edit(command("wrong-undo", 3, action="undo", target="agent-edit"))
		production_id = await render(work, 3)
		service.edit(command("undo-title", 3, action="undo", target="human-title"))
		service.edit(command("undo-agent", 4, action="undo", target="agent-edit"))
		assert work.projects.read("film").project.edit_timeline == project().edit_timeline
		assert (await work.processor.probe("source.mp4")).sha256 == hash_before
		await work.host.close()
		assert work.projects.read("film").number == 5 and not model.closed
	async with open_media_suite(media_root) as work:
		service = work.host.capabilities.require(EDITING)
		assert service.edit(request).revision == 2
		assert service.edit_state("film").current.number == 5
		assert service.edit_state("film").redo_command_id == "agent-edit"
		service.edit(command("redo-agent", 5, action="redo", target="agent-edit"))
		assert work.production.read(production_id).status == "ready"
		assert (await work.processor.probe("edited.mp4")).has_video
		assert not list(media_root.glob(".render-*"))


class WaitAfterCommit(ScriptedModel):
	def __init__(self, request):
		super().__init__([[tool("video_editing_apply", request.model_dump(mode="json", by_alias=True))]])
		self.committed = asyncio.Event()

	async def chat(self, messages, tools=None, **options):
		if self.requests:
			self.committed.set()
			await asyncio.Event().wait()
		return await super().chat(messages, tools, **options)


async def test_cancellation_after_commit_keeps_receipt_and_allows_explicit_undo(media_root):
	request = command("before-cancel", 1, [replace("/title", "Committed")])
	model = WaitAfterCommit(request)
	async with open_media_suite(media_root, registry=registry()) as work:
		await seed(work)
		editor = await agent(work, media_root, model)
		running = asyncio.create_task(editor.run("edit", options=RunOptions(stream=False)))
		try:
			await asyncio.wait_for(model.committed.wait(), 10)
		finally:
			running.cancel()
			with pytest.raises(asyncio.CancelledError):
				await running
		service = work.host.capabilities.require(EDITING)
		assert service.edit(request).revision == 2
		service.edit(command("undo-cancelled-run", 2, action="undo", target="before-cancel"))
		assert work.projects.read("film").project.title == "Film"
