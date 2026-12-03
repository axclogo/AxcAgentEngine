"""Tiny serial media fixtures and deterministic provider receipts. 小型串行媒体素材与确定性供应商回执。"""

import asyncio
import os
import shutil
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
import pytest_asyncio

from axc_agent_engine.host import create_host, task_runtime_plugin
from axc_agent_engine.plugins.media.media_generation.host import (
	GenerationResult,
	GenerationService,
	Quote,
	SQLiteJobStore,
	generation_batches_plugin,
	generation_plugin,
)
from axc_agent_engine.plugins.media.media_processing.host import FFmpegProcessor, processing_plugin
from axc_agent_engine.plugins.media.media_review.host import review_plugin
from axc_agent_engine.plugins.video.video_production.host import PRODUCTION, SQLiteProductionStore, production_plugin
from axc_agent_engine.plugins.video.video_project.host import SQLiteProjectStore, project_plugin


class FixtureProvider:
	def __init__(self, root, *, uncertain=False, running=False):
		self.root, self.uncertain, self.running = root, uncertain, running
		self.submissions = 0

	async def quote(self, request):
		return Quote(currency="test", maximum_cost=100, expires_at=time.time() + 60)

	async def submit(self, request, idempotency_key, quote):
		self.submissions += 1
		target = self.root / f"generated-{idempotency_key}.mp4"
		shutil.copyfile(self.root / "source.mp4", target)
		result = GenerationResult(
			remote_id=idempotency_key,
			status="running" if self.running else "succeeded",
			outputs=(str(target),),
			charged_cost=80,
		)
		(self.root / f"provider-{idempotency_key}.json").write_text(result.model_dump_json())
		if self.uncertain:
			raise TimeoutError("Provider accepted the write before the connection was lost")
		return result

	async def lookup(self, idempotency_key):
		path = self.root / f"provider-{idempotency_key}.json"
		return GenerationResult.model_validate_json(path.read_text()) if path.exists() else None

	async def cancel(self, idempotency_key):
		result = await self.lookup(idempotency_key)
		if result.status == "running":
			result = result.model_copy(update={"status": "cancelled"})
			(self.root / f"provider-{idempotency_key}.json").write_text(result.model_dump_json())
		return result


@pytest_asyncio.fixture
async def media_root(tmp_path):
	ffmpeg = shutil.which("ffmpeg")
	if ffmpeg is None or shutil.which("ffprobe") is None:
		pytest.fail("Local media acceptance requires host-installed FFmpeg and ffprobe")
	arguments = [
		ffmpeg,
		"-nostdin",
		"-hide_banner",
		"-loglevel",
		"error",
		"-n",
		"-threads",
		"1",
		"-filter_threads",
		"1",
		"-filter_complex_threads",
		"1",
		"-f",
		"lavfi",
		"-i",
		"color=c=blue:s=64x64:r=10",
		"-f",
		"lavfi",
		"-i",
		"sine=frequency=400:sample_rate=48000",
		"-t",
		"0.5",
		"-c:v",
		"libx264",
		"-threads",
		"1",
		"-pix_fmt",
		"yuv420p",
		"-c:a",
		"aac",
		str(tmp_path / "source.mp4"),
	]
	process = await asyncio.create_subprocess_exec(*arguments, stderr=asyncio.subprocess.PIPE)
	_, stderr = await process.communicate()
	assert process.returncode == 0, stderr.decode()
	return tmp_path


@dataclass
class Workstation:
	host: object
	projects: SQLiteProjectStore
	jobs: SQLiteJobStore
	productions: SQLiteProductionStore
	generation: GenerationService
	processor: FFmpegProcessor
	provider: FixtureProvider

	@property
	def production(self):
		return self.host.capabilities.require(PRODUCTION)


@asynccontextmanager
async def open_workstation(root, *, provider=None, reviewer=None, registry=None, task_resources=None):
	projects = SQLiteProjectStore(root / "projects.db")
	jobs = SQLiteJobStore(root / "jobs.db")
	productions = SQLiteProductionStore(root / "productions.db")
	processor = FFmpegProcessor(root)
	provider = FixtureProvider(root) if provider is None else provider
	generation = GenerationService(jobs, {"fixture": provider}, budget=1000, currency="test")
	host = create_host(
		plugin_registry=registry,
		runtime_plugins=(
			project_plugin(projects),
			generation_plugin(generation),
			generation_batches_plugin(generation),
			processing_plugin(processor),
			review_plugin(reviewer),
			production_plugin(productions),
			*((task_runtime_plugin(task_resources),) if task_resources is not None else ()),
		),
	)
	try:
		yield Workstation(host, projects, jobs, productions, generation, processor, provider)
	finally:
		await host.close()
		await processor.close()
		projects.close()
		jobs.close()
		productions.close()


@pytest.fixture
def media_font(media_root):
	path = Path(os.environ.get("AXC_MEDIA_TEST_FONT", "/System/Library/Fonts/Supplemental/Arial.ttf"))
	if not path.is_file():
		pytest.fail("Set AXC_MEDIA_TEST_FONT to an installed TrueType font for caption acceptance")
	shutil.copyfile(path, media_root / "font.ttf")
	return "font.ttf"
