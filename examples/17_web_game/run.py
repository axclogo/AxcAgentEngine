"""Version, preview, playtest and prepare a local web game. 网页游戏版本、预览、试玩和本地交付准备。"""

import argparse
import asyncio
import json
import shutil
from pathlib import Path

from axc_agent_engine.host import WorkspaceCommandExecutor, create_host
from axc_agent_engine.plugins.general.development.app_project.host import (
	PROJECTS,
	CommitRequest,
	SQLiteSourceStore,
	project_plugin,
)
from axc_agent_engine.plugins.general.development.app_release.host import (
	RELEASES,
	DirectoryPublisher,
	ReleaseRequest,
	release_plugin,
)
from axc_agent_engine.plugins.general.development.app_runtime.host import (
	RUNTIME,
	LocalProcessDriver,
	runtime_plugin,
	static_launch,
)
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	INTERACTION,
	Assertion,
	Interaction,
	PlaywrightDriver,
	SessionSpec,
	TestPlan,
	TestStep,
	interaction_plugin,
)


async def playtest(host, url, digest):
	return await host.capabilities.require(INTERACTION).test(
		TestPlan(
			source_digest=digest,
			session=SessionSpec(url=url, record_video=True),
			steps=(
				TestStep(
					action=Interaction(kind="click", role="button", name="Jump"),
					checks=(
						Assertion(kind="state_equals", path=("score",), expected=1),
						Assertion(kind="no_errors"),
					),
				),
			),
		)
	)


async def execute(host, root, port):
	url = f"http://127.0.0.1:{port}"
	projects = host.capabilities.require(PROJECTS)
	revision = projects.commit(
		CommitRequest(
			project_id="jump",
			directory=str(root / "source"),
			files=("index.html",),
			expected_revision=0,
			engine="web",
		)
	)
	projects.checkout("jump", revision.number, str(root / "preview"))
	await host.capabilities.require(RUNTIME).start(static_launch(str(root / "preview"), port))
	evidence = await playtest(host, url, revision.digest)
	if not evidence.passed:
		raise RuntimeError(evidence.model_dump_json())
	release = host.capabilities.require(RELEASES).prepare(
		ReleaseRequest(
			directory=str(root / "preview"),
			files=("index.html",),
			source_digest=revision.digest,
			entrypoint="index.html",
		)
	)
	projects.archive("jump", revision.number, str(root / "source.zip"))
	result = {"release": release.model_dump(mode="json"), "evidence": evidence.model_dump(mode="json")}
	(root / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
	return result


async def main(root: Path, browser, port: int):
	root.mkdir(parents=True, exist_ok=False)
	source = root / "source"
	source.mkdir()
	shutil.copyfile(Path(__file__).with_name("index.html"), source / "index.html")
	store = SQLiteSourceStore(root / "sources")
	url = f"http://127.0.0.1:{port}"
	try:
		host = create_host(
			runtime_plugins=(
				project_plugin(store),
				runtime_plugin(root / "runtime", LocalProcessDriver(), WorkspaceCommandExecutor(str(root))),
				interaction_plugin(PlaywrightDriver(browser, allowed_origins=(url,)), root / "evidence"),
				release_plugin(root / "releases", DirectoryPublisher(root / "published")),
			)
		)
		try:
			return await execute(host, root, port)
		finally:
			await host.close()
	finally:
		store.close()


async def cli(args):
	from playwright.async_api import async_playwright

	async with async_playwright() as playwright:
		browser = await playwright.chromium.launch(executable_path=args.browser, headless=True)
		try:
			return await main(args.workspace, browser, args.port)
		finally:
			await browser.close()


if __name__ == "__main__":
	parser = argparse.ArgumentParser(description="Run an isolated local browser and prepare a web game")
	parser.add_argument("--workspace", required=True, type=Path)
	parser.add_argument("--browser", required=True)
	parser.add_argument("--port", type=int, default=8765)
	print(json.dumps(asyncio.run(cli(parser.parse_args())), ensure_ascii=False, indent=2))
