"""Opt-in browser acceptance; never run without explicit application permission. 浏览器验收仅在明确获准启动后运行。"""

import asyncio
import json
import time
from pathlib import Path

import pytest

from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.general.development.app_runtime.host import static_launch
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	INTERACTION,
	Assertion,
	Capture,
	Interaction,
	InteractionDriver,
	InteractionPort,
	InteractionSession,
	Observation,
	PlaywrightDriver,
	SessionSpec,
	interaction_plugin,
)
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	TestEvidence as InteractionEvidence,
)
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	TestPlan as InteractionPlan,
)
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	TestStep as InteractionStep,
)


async def test_real_browser_input_snapshot_and_error_evidence(runtime, browser, tmp_path, free_port):
	_, processes = runtime
	web = tmp_path / "web"
	web.mkdir()
	(web / "index.html").write_text("""<!doctype html><title>Game</title><link rel="icon" href="data:,">
<button id="jump" onclick="score++;document.querySelector('output').textContent=score">Jump</button>
<output>0</output><script>let score=0;globalThis.__axcPlaytest={snapshot:()=>({score}),reset:()=>{score=0},
setSeed:(n)=>{},step:(n)=>{score+=n}};window.addEventListener('keydown',()=>score++);</script>""")
	process = await processes.start(static_launch(str(web), free_port))
	url = f"http://127.0.0.1:{free_port}"
	driver = PlaywrightDriver(browser, allowed_origins=(url,))
	assert isinstance(driver, InteractionDriver)
	host = create_host(runtime_plugins=(interaction_plugin(driver, tmp_path / "browser-tests"),))
	try:
		service: InteractionPort = host.capabilities.require(INTERACTION)
		plan = InteractionPlan(
			source_digest="host-bound-fixture",
			session=SessionSpec(url=url),
			steps=(
				InteractionStep(
					action=Interaction(kind="click", role="button", name="Jump"),
					checks=(Assertion(kind="state_equals", path=("score",), expected=1), Assertion(kind="no_errors")),
				),
			),
		)
		evidence: InteractionEvidence = await service.test(plan)
		assert isinstance(evidence.observations[0], Observation)
		assert isinstance(evidence.captures[0], Capture)
		assert evidence.passed and Path(evidence.captures[0].path).read_bytes().startswith(b"\x89PNG")
		first = await service.open(SessionSpec(url=url))
		second = await service.open(SessionSpec(url=url))
		await service.act_together(
			{first: Interaction(kind="key", text="Space"), second: Interaction(kind="click", selector="#jump")}
		)
		assert (await service.inspect(first, state=True)).state == {"score": 1}
		assert (await service.inspect(second, state=True)).state == {"score": 1}
		await host.close()
		assert browser.is_connected()
		folder = tmp_path / "direct-player"
		folder.mkdir()
		player: InteractionSession = await driver.open(SessionSpec(url=url), folder)
		try:
			assert (await player.inspect()).title == "Game"
		finally:
			await player.close()
	finally:
		await host.close()
		await processes.stop(process.id)


@pytest.mark.parametrize("stop_mode", ["end", "host_close", "expiry"])
async def test_real_browser_pending_bridge_is_terminated(runtime, browser, tmp_path, free_port, stop_mode):
	from playwright.async_api import Error

	_, processes = runtime
	web = tmp_path / "web"
	web.mkdir()
	(web / "index.html").write_text("""<title>Blocked</title><link rel="icon" href="data:,">
<script>globalThis.__axcPlaytest={step:()=>{globalThis.entered=true;return new Promise(()=>{});}};</script>""")
	process = await processes.start(static_launch(str(web), free_port))
	url = f"http://127.0.0.1:{free_port}"
	driver = PlaywrightDriver(browser, allowed_origins=(url,))
	host = create_host(runtime_plugins=(interaction_plugin(driver, tmp_path / "evidence"),))
	service = host.capabilities.require(INTERACTION)
	identifier = await service.open(SessionSpec(url=url, lifetime=0.5 if stop_mode == "expiry" else 30))
	page = browser.contexts[0].pages[0]
	operation = asyncio.create_task(service.act(identifier, Interaction(kind="bridge", method="step")))
	try:
		await page.wait_for_function("globalThis.entered === true")
		began = time.monotonic()
		async with asyncio.timeout(5):
			if stop_mode == "end":
				await service.end(identifier)
			elif stop_mode == "host_close":
				await host.close()
			with pytest.raises(Error, match="closed"):
				await operation
			while service.active():
				await asyncio.sleep(0.01)
		assert time.monotonic() - began < 5
		assert json.loads((tmp_path / "evidence" / identifier / "closed.json").read_text())["closed"]
		assert browser.is_connected() and not browser.contexts
	finally:
		await host.close()
		await processes.stop(process.id)
