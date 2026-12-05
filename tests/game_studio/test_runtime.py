"""Exercise actual process lifetime and shutdown. 验证真实进程生命周期与关闭。"""

import asyncio
import os
import sys
import time

import httpx
import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.plugins.general.development.app_runtime.host import (
	CommandRequest,
	LaunchSpec,
	LocalProcessDriver,
	ProcessDriver,
	ProcessHandle,
	ProcessRecord,
	RuntimePort,
	static_launch,
)


async def test_static_preview_ranges_restart_and_close(runtime, tmp_path, free_port):
	host, service = runtime
	assert isinstance(service, RuntimePort) and isinstance(LocalProcessDriver(), ProcessDriver)
	web = tmp_path / "web"
	web.mkdir()
	(web / "index.html").write_text("<h1>game</h1>")
	(web / "module.wasm").write_bytes(b"0123456789")
	record: ProcessRecord = await service.start(static_launch(str(web), free_port))
	assert all(isinstance(handle, ProcessHandle) for handle in service._handles.values())
	async with httpx.AsyncClient(trust_env=False) as client:
		url = f"http://127.0.0.1:{free_port}"
		response = await client.get(url)
		assert response.status_code == 200 and "game" in response.text
		assert response.headers["cross-origin-embedder-policy"] == "require-corp"
		part = await client.get(url + "/module.wasm", headers={"Range": "bytes=2-4"})
		assert part.status_code == 206 and part.content == b"234"
		assert "application/wasm" in part.headers["content-type"]
		assert (await client.get(url + "/missing")).status_code == 404
	with pytest.raises(StateConflictError):
		await service.start(static_launch(str(web), free_port))
	new = await service.restart(record.id)
	assert new.id != record.id and service.read(record.id).status == "stopped"
	assert "AXC_READY" in service.logs(new.id)["text"]
	await host.close()
	assert service.read(new.id).status == "stopped"
	with pytest.raises(RuntimeError, match="closed"):
		await service.start(new.spec)


async def test_start_timeout_cancel_and_exit(runtime, tmp_path):
	_, service = runtime
	spec = LaunchSpec(
		argv=(sys.executable, "-c", "import time; time.sleep(30)"),
		cwd=str(tmp_path),
		ready_text="NEVER",
		startup_timeout=0.15,
	)
	with pytest.raises(TimeoutError):
		await service.start(spec)
	assert not service._handles
	operation = asyncio.create_task(service.start(spec.model_copy(update={"startup_timeout": 20})))
	await asyncio.sleep(0.05)
	operation.cancel()
	with pytest.raises(asyncio.CancelledError):
		await operation
	assert not service._handles
	record = await service.start(
		LaunchSpec(argv=(sys.executable, "-c", "import time; time.sleep(.2)"), cwd=str(tmp_path))
	)
	await asyncio.sleep(0.4)
	assert service.read(record.id).status == "exited"


async def test_build_output_and_failure(runtime, tmp_path):
	_, service = runtime
	request = CommandRequest(
		argv=(sys.executable, "-c", "from pathlib import Path; Path('built').write_text('ok')"),
		cwd=str(tmp_path),
		outputs=("built",),
	)
	assert (await service.command(request)).exit_code == 0
	with pytest.raises(RuntimeError, match="Command failed"):
		await service.command(
			request.model_copy(update={"argv": (sys.executable, "-c", "raise RuntimeError('failed')")})
		)
	with pytest.raises(FileNotFoundError):
		await service.command(request.model_copy(update={"outputs": ("missing",)}))


async def test_cancelling_stop_still_force_terminates_an_uncooperative_process(runtime, tmp_path):
	_, service = runtime
	record = await service.start(
		LaunchSpec(
			argv=(
				sys.executable,
				"-c",
				(
					"import signal,time; signal.signal(signal.SIGTERM,signal.SIG_IGN); "
					"print('READY',flush=True); time.sleep(30)"
				),
			),
			cwd=str(tmp_path),
			ready_text="READY",
		)
	)
	started = time.monotonic()
	stop = asyncio.create_task(service.stop(record.id))
	await asyncio.sleep(0.1)
	stop.cancel()
	with pytest.raises(asyncio.CancelledError):
		await stop
	assert time.monotonic() - started < 5
	with pytest.raises(ProcessLookupError):
		os.kill(int(record.resource_id), 0)
	assert (await service.stop(record.id)).status == "stopped"


async def test_stop_while_real_process_waits_for_readiness(runtime, tmp_path):
	_, service = runtime
	start = asyncio.create_task(
		service.start(
			LaunchSpec(
				argv=(sys.executable, "-c", "import time; print('BOOTED',flush=True); time.sleep(30)"),
				cwd=str(tmp_path),
				ready_text="NEVER",
				startup_timeout=20,
			)
		)
	)
	async with asyncio.timeout(5):
		while not service.list_processes() or not service.list_processes()[0].resource_id:
			await asyncio.sleep(0.01)
	record = service.list_processes()[0]
	began = time.monotonic()
	assert (await service.stop(record.id)).status == "stopped"
	assert time.monotonic() - began < 5
	with pytest.raises(asyncio.CancelledError):
		await start
	with pytest.raises(ProcessLookupError):
		os.kill(int(record.resource_id), 0)
	await asyncio.sleep(0.1)
	assert service.read(record.id).status == "stopped"
	assert not service._handles and not service._monitors and not service._calls
