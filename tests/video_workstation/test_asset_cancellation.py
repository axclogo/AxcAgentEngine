"""Stop imports before copying the remaining file or committing a record. 停止导入后不继续复制余下文件或提交记录。"""

import asyncio
import time
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.media.media_assets.host import ASSETS, AssetImport, SQLiteAssetStore, assets_plugin
from axc_agent_engine.plugins.media.media_processing.host import FFmpegProcessor, processing_plugin


@pytest.mark.parametrize("shutdown", [False, True])
async def test_cancelled_import_stops_copy_and_preserves_source(tmp_path, monkeypatch, shutdown):
	source = tmp_path / "source.txt"
	with source.open("wb") as stream:
		stream.truncate(64 * 1024 * 1024)
	copied, original = [], Path.open

	@contextmanager
	def slow_source(path, *args, **kwargs):
		with original(path, *args, **kwargs) as stream:

			def read(size):
				block = stream.read(size)
				copied.append(len(block))
				time.sleep(0.002)
				return block

			yield SimpleNamespace(read=read) if path == source else stream

	monkeypatch.setattr(Path, "open", slow_source)
	processor = FFmpegProcessor(tmp_path)
	store = SQLiteAssetStore(tmp_path / "assets.db", tmp_path, quota_bytes=128 * 1024 * 1024)
	host = create_host(runtime_plugins=(processing_plugin(processor), assets_plugin(store)))
	operation = asyncio.create_task(
		host.capabilities.require(ASSETS).import_file(
			AssetImport(path=source.name, name="text", kind="text", provenance="host"),
		)
	)
	try:
		while not copied:
			await asyncio.sleep(0.001)
		started = time.monotonic()
		if shutdown:
			await host.close()
		else:
			operation.cancel()
		with pytest.raises((RuntimeError, asyncio.CancelledError)):
			await operation
		assert time.monotonic() - started < 5 and sum(copied) < source.stat().st_size
		assert store.all() == () and not list(store.files.iterdir())
	finally:
		await host.close()
		await processor.close()
		store.close()
