"""Public composition with test ports, never real application launch. 使用测试端口公开装配，绝不启动实际应用。"""

import asyncio
from pathlib import Path

import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.host import AgentModels, PluginRegistry, ReActPlugin, RunOptions, create_host
from axc_agent_engine.plugins.game.game_studio.host import GameStudioPlugin
from axc_agent_engine.plugins.game.godot.host import GODOT, GodotExport, GodotStep, GodotTest, godot_plugin
from axc_agent_engine.plugins.general.development.app_project.host import PROJECTS, SQLiteSourceStore, project_plugin
from axc_agent_engine.plugins.general.development.app_release.host import DirectoryPublisher, release_plugin
from axc_agent_engine.plugins.general.development.app_runtime.host import RUNTIME, LaunchSpec, runtime_plugin
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	INTERACTION,
	Assertion,
	Interaction,
	SessionSpec,
	interaction_plugin,
)
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	TestPlan as InteractionPlan,
)
from axc_agent_engine.plugins.general.testing.interaction_test.host import (
	TestStep as InteractionStep,
)
from tests.docs.models import ScriptedModel, tool
from tests.game_studio.offline_fixtures import FixtureCommands, MemoryInteraction, MemoryProcesses


@pytest.fixture(autouse=True)
def prohibit_process_launch(monkeypatch):
	async def forbidden(*args, **kwargs):
		raise AssertionError("Offline tests must not start application processes")

	monkeypatch.setattr(asyncio, "create_subprocess_exec", forbidden)
	monkeypatch.setattr(asyncio, "create_subprocess_shell", forbidden)


@pytest.fixture
async def suite(tmp_path):
	sources = SQLiteSourceStore(tmp_path / "sources")
	driver, commands, interaction = MemoryProcesses(), FixtureCommands(), MemoryInteraction()
	binary = tmp_path / "godot-test-port"
	binary.write_text("Never executed")
	registry = PluginRegistry()
	registry.register_plugins((ReActPlugin, GameStudioPlugin))
	host = create_host(
		plugin_registry=registry,
		runtime_plugins=(
			project_plugin(sources),
			runtime_plugin(tmp_path / "runtime", driver, commands),
			interaction_plugin(interaction, tmp_path / "interaction"),
			godot_plugin(str(binary), tmp_path / "godot"),
			release_plugin(tmp_path / "releases", DirectoryPublisher(tmp_path / "delivery")),
		),
	)
	try:
		yield host, driver, commands, interaction
	finally:
		await host.close()
		sources.close()


def test_game_tool_model_descriptions_keep_operational_warnings():
	registry = PluginRegistry()
	registry.register_plugin(GameStudioPlugin)
	declarations = {tool.name: tool for tool in registry.get_plugin_declaration("game_studio").tools}
	from axc_agent_engine.plugins.game.game_studio.tools import BINDINGS

	assert set(declarations) == {binding[0] for binding in BINDINGS}
	assert all(tool.description.strip() for tool in declarations.values())
	assert "unknown write" in declarations["release_reconcile"].description
	assert "only when the host explicitly allows" in declarations["release_publish"].description
	assert declarations["source_commit"].description != declarations["source_read"].description


async def test_owned_handle_closed_without_closing_host_driver(suite, tmp_path):
	host, driver, _, _ = suite
	service = host.capabilities.require(RUNTIME)
	record = await service.start(LaunchSpec(argv=("test-port",), cwd=str(tmp_path), ready_text="READY"))
	assert record.status == "running"
	assert service.list_processes() == (record,)
	assert service.list_processes(after=record.id) == ()
	await host.close()
	assert service.read(record.id).status == "stopped"
	assert driver.handles[0].terminations == 1


async def test_godot_command_mapping_and_error_policy(suite, godot_project, tmp_path):
	host, _, commands, _ = suite
	service = host.capabilities.require(GODOT)
	assert (await service.inspect(str(godot_project)))["name"] == "Fixture"
	assert "--headless" in commands.requests[-1].argv
	plan = GodotTest(directory=str(godot_project), steps=(GodotStep(kind="assert", property="score", value=1),))
	assert (await service.test(plan)).passed
	commands.passed = False
	assert not (await service.test(plan)).passed
	result = await service.export(
		GodotExport(directory=str(godot_project), preset="Pack", mode="pack", output=str(tmp_path / "export/game.pck"))
	)
	assert Path(result["output"]).read_bytes() == b"fixture-export"
	commands.error = "SCRIPT ERROR: fixture parse failure"
	with pytest.raises(RuntimeError, match="reported an error"):
		await service.import_project(str(godot_project))
	with pytest.raises(ValueError, match="headless"):
		await service.test(plan.model_copy(update={"steps": (GodotStep(kind="snapshot"),)}))


async def test_interaction_evidence_reopen_and_tamper(suite, tmp_path):
	host, _, _, driver = suite
	service = host.capabilities.require(INTERACTION)
	plan = InteractionPlan(
		source_digest="source-1",
		session=SessionSpec(url="http://fixture.invalid"),
		steps=(
			InteractionStep(
				action=Interaction(kind="click"), checks=(Assertion(kind="state_equals", path=("score",), expected=1),)
			),
		),
	)
	record = await service.test(plan)
	assert record.passed and driver.sessions[0].closed
	assert service.evidence(record.id) == record
	other = create_host(runtime_plugins=(interaction_plugin(driver, tmp_path / "interaction"),))
	try:
		assert other.capabilities.require(INTERACTION).evidence(record.id) == record
	finally:
		await other.close()
	Path(record.captures[0].path).write_bytes(b"changed")
	with pytest.raises(ValueError, match="changed"):
		service.evidence(record.id)


async def test_independent_players_limit_and_expiry(suite):
	host, _, _, driver = suite
	service = host.capabilities.require(INTERACTION)
	spec = SessionSpec(url="http://fixture.invalid")
	first, second = await service.open(spec), await service.open(spec)
	assert service.active() == (first, second)
	with pytest.raises(StateConflictError):
		await service.open(spec)
	results = await service.act_together({first: Interaction(kind="click"), second: Interaction(kind="click")})
	assert set(results) == {first, second}
	await service.end(first)
	assert (await service.inspect(second, state=True)).state == {"score": 1}
	await service.end(second)
	short = await service.open(spec.model_copy(update={"lifetime": 0.01}))
	await asyncio.sleep(0.03)
	with pytest.raises(TimeoutError):
		await service.inspect(short)
	assert (await service.end(short))["closed"]
	assert all(session.closed for session in driver.sessions)


async def test_agent_uses_new_tools_through_existing_react(suite, tmp_path, godot_project):
	host, _, _, _ = suite
	config = tmp_path / "agent.yaml"
	config.write_text(
		"name: game-maker\nruntime:\n  allowed_capabilities: [game_studio_moderate]\n"
		"plugins:\n  react: {enabled: true}\n  game_studio: {enabled: true}\n"
	)
	request = {
		"project_id": "game",
		"directory": str(godot_project),
		"engine": "godot4",
		"files": [path.name for path in godot_project.iterdir()],
		"expected_revision": 0,
	}
	model = ScriptedModel([[tool("source_commit", request)], "candidate saved"])
	agent = await host.load_agent_template(config).instantiate(models=AgentModels(default=model))
	assert await agent.run("保存工程版本", options=RunOptions(stream=False)) == "candidate saved"
	assert host.capabilities.require(PROJECTS).read("game").number == 1
	assert not model.closed


async def test_cancelled_interaction_closes_context(suite):
	host, _, _, driver = suite
	service = host.capabilities.require(INTERACTION)
	plan = InteractionPlan(
		source_digest="source",
		session=SessionSpec(url="http://fixture.invalid"),
		steps=(InteractionStep(action=Interaction(kind="wait", duration_ms=5000)),),
	)
	operation = asyncio.create_task(service.test(plan))
	await asyncio.sleep(0.02)
	operation.cancel()
	with pytest.raises(asyncio.CancelledError):
		await operation
	assert driver.sessions[0].closed and not service.sessions


async def test_runtime_cleanup_failure_is_reported_and_retryable(suite, tmp_path):
	host, driver, _, _ = suite
	service = host.capabilities.require(RUNTIME)
	record = await service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path)))
	await asyncio.sleep(0)
	handle = driver.handles[0]
	terminate = handle.terminate
	failed = False

	async def fails_once():
		nonlocal failed
		if not failed:
			failed = True
			raise OSError("fixture cleanup failure")
		await terminate()

	handle.terminate = fails_once
	with pytest.raises(BaseExceptionGroup, match="cleanup failed"):
		await service.stop(record.id)
	assert record.id in service._handles
	assert (await service.stop(record.id)).status == "stopped"
	assert handle.terminations == 1


async def test_expiry_during_plan_is_an_error_not_a_pass(suite):
	host, _, _, driver = suite
	service = host.capabilities.require(INTERACTION)
	plan = InteractionPlan(
		source_digest="source",
		session=SessionSpec(url="http://fixture.invalid", lifetime=0.01),
		steps=(
			InteractionStep(
				action=Interaction(kind="wait", duration_ms=50), capture=False, checks=(Assertion(kind="no_errors"),)
			),
		),
	)
	with pytest.raises(TimeoutError):
		await service.test(plan)
	assert driver.sessions[-1].closed and not service.sessions


async def test_stop_before_monitor_first_turn_still_reclaims_handle(suite, tmp_path):
	host, driver, _, _ = suite
	service = host.capabilities.require(RUNTIME)
	record = await service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path)))
	await service.stop(record.id)
	assert driver.handles[-1].terminations == 1 and not service._handles


async def test_persisted_unknown_requires_host_reconciliation(suite, tmp_path):
	host, driver, commands, _ = suite
	service = host.capabilities.require(RUNTIME)
	record = await service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path)))
	await service.stop(record.id)
	path = tmp_path / "runtime" / f"{record.id}.json"
	path.write_text(record.model_dump_json())
	other = create_host(runtime_plugins=(runtime_plugin(tmp_path / "runtime", driver, commands),))
	try:
		reopened = other.capabilities.require(RUNTIME)
		assert reopened.read(record.id).status == "unknown"
		assert reopened.read(record.id).resource_id == "fixture-handle"
		with pytest.raises(StateConflictError):
			await reopened.restart(record.id)
		reopened.resolve_stopped(record.id, "Host fixture confirmed the original handle terminated")
		assert reopened.read(record.id).status == "stopped"
	finally:
		await other.close()


async def test_startup_counts_each_process_once_against_capacity(tmp_path):
	driver = MemoryProcesses()
	host = create_host(
		runtime_plugins=(runtime_plugin(tmp_path / "runtime", driver, FixtureCommands(), max_processes=2),)
	)
	service = host.capabilities.require(RUNTIME)
	first = asyncio.create_task(service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path), ready_text="WAIT")))
	try:
		async with asyncio.timeout(1):
			while not driver.handles:
				await asyncio.sleep(0)
		second = await service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path), ready_text="READY"))
		assert second.status == "running"
		with pytest.raises(StateConflictError, match="limit"):
			await service.start(second.spec)
		first.cancel()
		with pytest.raises(asyncio.CancelledError):
			await first
		assert len(driver.handles) == 2 and driver.handles[0].terminations == 1
	finally:
		await host.close()
	assert driver.handles[1].terminations == 1


async def test_failed_start_retains_handle_until_shutdown_cleanup_succeeds(tmp_path):
	driver = MemoryProcesses()
	launch = driver.launch
	attempts = []

	async def launch_with_failure(spec, log):
		handle = await launch(spec, log)
		terminate = handle.terminate

		async def fail_once():
			attempts.append("terminate")
			if len(attempts) == 1:
				raise OSError("cleanup unavailable")
			await terminate()

		handle.terminate = fail_once
		return handle

	driver.launch = launch_with_failure
	host = create_host(runtime_plugins=(runtime_plugin(tmp_path / "runtime", driver, FixtureCommands()),))
	service = host.capabilities.require(RUNTIME)
	try:
		with pytest.raises(OSError, match="cleanup unavailable"):
			await service.start(
				LaunchSpec(argv=("fixture",), cwd=str(tmp_path), ready_text="WAIT", startup_timeout=0.01)
			)
		assert service.list_processes()[0].status == "failed"
		assert driver.handles[0].returncode is None
	finally:
		await host.close()
	assert attempts == ["terminate", "terminate"]
	assert driver.handles[0].returncode == -15


async def test_failed_session_directory_creation_does_not_reserve_capacity(suite, tmp_path, monkeypatch):
	host, _, _, driver = suite
	service = host.capabilities.require(INTERACTION)
	mkdir = Path.mkdir

	def fail_session(path, *args, **kwargs):
		if path.parent == tmp_path / "interaction":
			raise OSError("session storage unavailable")
		return mkdir(path, *args, **kwargs)

	with monkeypatch.context() as patch:
		patch.setattr(Path, "mkdir", fail_session)
		with pytest.raises(OSError, match="storage unavailable"):
			await service.open(SessionSpec(url="https://fixture.invalid"))
	assert not service.active()
	first = await service.open(SessionSpec(url="https://fixture.invalid"))
	second = await service.open(SessionSpec(url="https://fixture.invalid"))
	assert service.active() == (first, second)
	await host.close()
	assert all(session.closed for session in driver.sessions)


async def test_failed_start_record_does_not_reserve_capacity(suite, tmp_path, monkeypatch):
	host, driver, _, _ = suite
	service = host.capabilities.require(RUNTIME)
	write_text = Path.write_text

	def fail_record(path, *args, **kwargs):
		if path.parent == tmp_path / "runtime" and path.suffix == ".tmp":
			raise OSError("process storage unavailable")
		return write_text(path, *args, **kwargs)

	with monkeypatch.context() as patch:
		patch.setattr(Path, "write_text", fail_record)
		with pytest.raises(OSError, match="storage unavailable"):
			await service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path)))
	assert not driver.handles
	record = await service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path)))
	assert record.status == "running"
	await host.close()
	assert driver.handles[0].terminations == 1


async def test_host_close_joins_startup_before_reclaiming_its_handle(tmp_path):
	driver = MemoryProcesses()
	launch = driver.launch
	terminating = asyncio.Event()
	release = asyncio.Event()

	async def launch_delayed_cleanup(spec, log):
		handle = await launch(spec, log)
		terminate = handle.terminate

		async def delayed_terminate():
			terminating.set()
			await release.wait()
			await terminate()

		handle.terminate = delayed_terminate
		return handle

	driver.launch = launch_delayed_cleanup
	host = create_host(runtime_plugins=(runtime_plugin(tmp_path / "runtime", driver, FixtureCommands()),))
	service = host.capabilities.require(RUNTIME)
	start = asyncio.create_task(service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path), ready_text="WAIT")))
	async with asyncio.timeout(2):
		while not driver.handles:
			await asyncio.sleep(0)
		closing = asyncio.create_task(host.close())
		await terminating.wait()
		assert not closing.done()
		release.set()
		await closing
	with pytest.raises(asyncio.CancelledError):
		await start
	assert driver.handles[0].terminations == 1
	assert not service._handles and not service._calls and not service._monitors
	assert service.list_processes()[0].status == "failed"


async def test_stop_during_launch_cancels_start_before_it_can_resume(tmp_path):
	entered = asyncio.Event()
	release = asyncio.Event()
	driver = MemoryProcesses()
	launch = driver.launch

	async def delayed_launch(spec, log):
		entered.set()
		await release.wait()
		return await launch(spec, log)

	driver.launch = delayed_launch
	host = create_host(runtime_plugins=(runtime_plugin(tmp_path / "runtime", driver, FixtureCommands()),))
	service = host.capabilities.require(RUNTIME)
	try:
		start = asyncio.create_task(service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path))))
		await entered.wait()
		identifier = service.list_processes()[0].id
		assert (await service.stop(identifier)).status == "stopped"
		with pytest.raises(asyncio.CancelledError):
			await start
		release.set()
		await asyncio.sleep(0)
		assert not driver.handles and service.read(identifier).status == "stopped"
		assert (await service.start(LaunchSpec(argv=("fixture",), cwd=str(tmp_path)))).status == "running"
	finally:
		await host.close()
	assert all(handle.terminations == 1 for handle in driver.handles)


async def test_interaction_close_aborts_operation_without_waiting_for_its_lock(tmp_path):
	driver = MemoryInteraction()
	host = create_host(runtime_plugins=(interaction_plugin(driver, tmp_path / "interaction"),))
	service = host.capabilities.require(INTERACTION)
	identifier = await service.open(SessionSpec(url="https://fixture.invalid"))
	session = driver.sessions[0]
	entered, terminated = asyncio.Event(), asyncio.Event()
	close = session.close

	async def blocked_action(action):
		entered.set()
		await terminated.wait()
		raise RuntimeError("session terminated")

	async def terminate_session():
		assert session.lock.locked()
		terminated.set()
		return await close()

	session.act, session.close = blocked_action, terminate_session
	operation = asyncio.create_task(service.act(identifier, Interaction(kind="bridge")))
	await entered.wait()
	try:
		async with asyncio.timeout(1):
			assert (await service.end(identifier))["closed"]
		with pytest.raises(RuntimeError, match="session terminated"):
			await operation
		assert not service.active()
		assert (tmp_path / "interaction" / identifier / "closed.json").is_file()
	finally:
		await host.close()


async def test_cancelled_and_concurrent_end_share_one_completed_close(tmp_path):
	driver = MemoryInteraction()
	host = create_host(runtime_plugins=(interaction_plugin(driver, tmp_path / "interaction"),))
	service = host.capabilities.require(INTERACTION)
	identifier = await service.open(SessionSpec(url="https://fixture.invalid"))
	entered, release = asyncio.Event(), asyncio.Event()
	close = driver.sessions[0].close
	calls = []

	async def delayed_close():
		calls.append(identifier)
		entered.set()
		await release.wait()
		return await close()

	driver.sessions[0].close = delayed_close
	first = asyncio.create_task(service.end(identifier))
	await entered.wait()
	second = asyncio.create_task(service.end(identifier))
	first.cancel()
	release.set()
	with pytest.raises(asyncio.CancelledError):
		await first
	assert (await second)["closed"]
	assert calls == [identifier]
	assert not service.active() and not service._closing and not service.timers
	await host.close()
