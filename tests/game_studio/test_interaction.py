"""Opt-in browser acceptance; never run without explicit application permission. 浏览器验收仅在明确获准启动后运行。"""

from pathlib import Path

from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.general.development.app_runtime.host import static_launch
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	INTERACTION,
	Assertion,
	Interaction,
	PlaywrightDriver,
	SessionSpec,
	interaction_plugin,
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
	host = create_host(
		runtime_plugins=(
			interaction_plugin(PlaywrightDriver(browser, allowed_origins=(url,)), tmp_path / "browser-tests"),
		)
	)
	try:
		service = host.capabilities.require(INTERACTION)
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
		evidence = await service.test(plan)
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
	finally:
		await host.close()
		await processes.stop(process.id)
