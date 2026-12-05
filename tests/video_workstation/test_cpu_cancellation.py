"""Real worker cancellation through host media services. 经宿主媒体服务验证真实工作进程取消。"""

import asyncio
import os
import sys
import time
from pathlib import Path

import pytest
from PIL import Image

from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.media.media_processing.host import (
	TRANSFORMS,
	FFmpegProcessor,
	ImageRequest,
	transforms_plugin,
)


def slow_image(source, request, targets):
	Path(source).with_suffix(".started").write_text(str(os.getpid()))
	time.sleep(6)
	Path(targets[0]).write_bytes(b"late write")


@pytest.mark.parametrize("shutdown", [False, True])
async def test_image_cancel_and_close_terminate_work_before_cleanup(tmp_path, monkeypatch, shutdown):
	from axc_agent_engine.plugins.media.media_processing import image_processing

	monkeypatch.setattr(image_processing, "_image_files", slow_image)
	Image.new("RGB", (16, 16)).save(tmp_path / "source.png")
	processor = FFmpegProcessor(tmp_path)
	host = create_host(runtime_plugins=(transforms_plugin(processor),))
	operation = asyncio.create_task(
		host.capabilities.require(TRANSFORMS).process_image(ImageRequest(path="source.png", output="result.png"))
	)
	try:
		async with asyncio.timeout(10):
			while not (tmp_path / "source.started").exists():
				await asyncio.sleep(0.01)
		started = time.monotonic()
		if shutdown:
			await processor.close()
		else:
			operation.cancel()
		with pytest.raises((asyncio.CancelledError, RuntimeError)):
			await operation
		assert time.monotonic() - started < 5
		with pytest.raises(ProcessLookupError):
			os.kill(int((tmp_path / "source.started").read_text()), 0)
		assert not (tmp_path / "result.png").exists() and not list(tmp_path.glob(".image-*"))
	finally:
		await host.close()
		await processor.close()


async def test_cancel_during_process_launch_reclaims_the_real_child(tmp_path, monkeypatch):
	from axc_agent_engine.plugins.media.media_processing.host import PROCESSING, processing_plugin

	(tmp_path / "source.mp4").write_bytes(b"fixture")
	processor = FFmpegProcessor(tmp_path)
	host = create_host(runtime_plugins=(processing_plugin(processor),))
	launched, children = asyncio.Event(), []
	spawn = asyncio.create_subprocess_exec

	async def delayed_receipt(*args, **kwargs):
		process = await spawn(sys.executable, "-c", "import time; time.sleep(30)", **kwargs)
		children.append(process)
		launched.set()
		await asyncio.sleep(0.1)
		return process

	monkeypatch.setattr(asyncio, "create_subprocess_exec", delayed_receipt)
	operation = asyncio.create_task(host.capabilities.require(PROCESSING).thumbnail("source.mp4", "result.png"))
	try:
		await launched.wait()
		started = time.monotonic()
		operation.cancel()
		with pytest.raises(asyncio.CancelledError):
			await operation
		assert time.monotonic() - started < 5
		assert all(child.returncode is not None for child in children)
		assert not list(tmp_path.glob(".extract-*")) and not (tmp_path / "result.png").exists()
	finally:
		for child in children:
			if child.returncode is None:
				child.kill()
			await child.wait()
		await host.close()
		await processor.close()


async def test_ten_independent_hosts_transform_without_a_shared_queue(tmp_path):
	processors, hosts, operations = [], [], []
	for index in range(10):
		root = tmp_path / str(index)
		root.mkdir()
		Image.new("RGB", (1024, 1024), (index * 20, 30, 90)).save(root / "source.png")
		processor = FFmpegProcessor(root)
		processors.append(processor)
		host = create_host(runtime_plugins=(transforms_plugin(processor),))
		hosts.append(host)
		operations.append(
			asyncio.create_task(
				host.capabilities.require(TRANSFORMS).process_image(
					ImageRequest(path="source.png", output="result.png", width=2048, height=2048),
				)
			)
		)
	peak, longest_pause = 0, 0.0
	try:
		while not all(operation.done() for operation in operations):
			peak = max(peak, sum(worker.is_alive() for processor in processors for worker in processor._workers))
			started = time.monotonic()
			await asyncio.sleep(0.01)
			longest_pause = max(longest_pause, time.monotonic() - started)
		results = await asyncio.gather(*operations)
		assert peak == 10 and longest_pause < 1
		for index, (result,) in enumerate(results):
			with Image.open(result.path) as image:
				assert image.size == (2048, 2048) and image.getpixel((0, 0)) == (index * 20, 30, 90, 255)
	finally:
		await asyncio.gather(*(host.close() for host in hosts))
		await asyncio.gather(*(processor.close() for processor in processors))
	assert all(not processor._workers and not processor._processes for processor in processors)
