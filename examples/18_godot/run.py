"""Import, pin, test and export a real Godot project. 导入、固定、测试并导出真实 Godot 工程。"""

import argparse
import asyncio
import json
import shutil
from pathlib import Path

from axc_agent_engine.host import WorkspaceCommandExecutor, create_host
from axc_agent_engine.plugins.game.godot.host import GODOT, GodotExport, GodotRun, GodotStep, GodotTest, godot_plugin
from axc_agent_engine.plugins.general.development.app_project.host import (
	PROJECTS,
	CommitRequest,
	SQLiteSourceStore,
	project_plugin,
)
from axc_agent_engine.plugins.general.development.app_runtime.host import RUNTIME, LocalProcessDriver, runtime_plugin


async def execute(host, root, rendered):
	godot = host.capabilities.require(GODOT)
	directory = str(root / "project")
	await godot.import_project(directory)
	files = tuple(path.name for path in (root / "project").iterdir() if path.is_file())
	revision = host.capabilities.require(PROJECTS).commit(
		CommitRequest(
			project_id="jump",
			directory=directory,
			files=files,
			expected_revision=0,
			engine="godot4",
		)
	)
	steps = (GodotStep(kind="action", name="ui_accept"), GodotStep(kind="assert", property="score", value=1))
	if rendered:
		steps += (GodotStep(kind="snapshot"),)
	evidence = await godot.test(GodotTest(directory=directory, steps=steps, headless=not rendered))
	if not evidence.passed:
		raise RuntimeError(evidence.model_dump_json())
	build = await godot.export(
		GodotExport(directory=directory, preset="Pack", mode="pack", output=str(root / "build/game.pck"))
	)
	process = await godot.run(GodotRun(directory=directory))
	stopped = await host.capabilities.require(RUNTIME).stop(process.id)
	if stopped.status != "stopped":
		raise RuntimeError(f"Game stop was not confirmed: {stopped.status}")
	return {"revision": revision.model_dump(mode="json"), "evidence": evidence.model_dump(mode="json"), "build": build}


async def main(root: Path, executable: str, rendered: bool = False):
	root.mkdir(parents=True, exist_ok=False)
	shutil.copytree(Path(__file__).with_name("project"), root / "project")
	store = SQLiteSourceStore(root / "sources")
	try:
		host = create_host(
			runtime_plugins=(
				project_plugin(store),
				runtime_plugin(root / "runtime", LocalProcessDriver(), WorkspaceCommandExecutor(str(root))),
				godot_plugin(executable, root / "evidence"),
			)
		)
		try:
			result = await execute(host, root, rendered)
			(root / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
			return result
		finally:
			await host.close()
	finally:
		store.close()


if __name__ == "__main__":
	parser = argparse.ArgumentParser(description="Test Godot and export a resource pack, without downloading an engine")
	parser.add_argument("--workspace", required=True, type=Path)
	parser.add_argument("--godot", required=True)
	parser.add_argument("--rendered", action="store_true")
	args = parser.parse_args()
	print(json.dumps(asyncio.run(main(args.workspace, args.godot, args.rendered)), ensure_ascii=False, indent=2))
