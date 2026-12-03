"""Full optional media composition through the public host. 通过公开宿主装配全部可选媒体能力。"""

from contextlib import asynccontextmanager
from dataclasses import dataclass

from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.media.media_assets.host import ASSETS, SQLiteAssetStore, assets_plugin
from axc_agent_engine.plugins.media.media_generation.host import (
	GenerationService,
	SQLiteJobStore,
	generation_batches_plugin,
	generation_plugin,
)
from axc_agent_engine.plugins.media.media_processing.host import FFmpegProcessor, processing_plugin, transforms_plugin
from axc_agent_engine.plugins.media.media_review.host import review_plugin
from axc_agent_engine.plugins.media.media_workflow.host import WORKFLOWS, SQLiteRecipeStore, workflows_plugin
from axc_agent_engine.plugins.video.video_production.host import PRODUCTION, SQLiteProductionStore, production_plugin
from axc_agent_engine.plugins.video.video_project.host import SQLiteProjectStore, project_editing_plugin, project_plugin
from tests.video_workstation.conftest import FixtureProvider


@dataclass
class MediaSuite:
	host: object
	processor: FFmpegProcessor
	generation: GenerationService
	projects: SQLiteProjectStore
	asset_store: SQLiteAssetStore

	@property
	def workflow(self):
		return self.host.capabilities.require(WORKFLOWS)

	@property
	def assets(self):
		return self.host.capabilities.require(ASSETS)

	@property
	def production(self):
		return self.host.capabilities.require(PRODUCTION)


@asynccontextmanager
async def open_media_suite(root, *, provider=None, registry=None):
	processor = FFmpegProcessor(root)
	jobs = SQLiteJobStore(root / "jobs.db")
	assets = SQLiteAssetStore(root / "assets.db", root, quota_bytes=10_000_000)
	recipes = SQLiteRecipeStore(root / "recipes.db")
	projects = SQLiteProjectStore(root / "projects.db")
	productions = SQLiteProductionStore(root / "productions.db")
	provider = FixtureProvider(root) if provider is None else provider
	generation = GenerationService(jobs, {"fixture": provider}, budget=1000, currency="test")
	host = create_host(
		plugin_registry=registry,
		runtime_plugins=(
			processing_plugin(processor),
			transforms_plugin(processor),
			generation_plugin(generation),
			generation_batches_plugin(generation),
			assets_plugin(assets),
			workflows_plugin(recipes),
			project_plugin(projects),
			project_editing_plugin(projects),
			review_plugin(),
			production_plugin(productions),
		),
	)
	try:
		yield MediaSuite(host, processor, generation, projects, assets)
	finally:
		await host.close()
		await processor.close()
		for store in (jobs, assets, recipes, projects, productions):
			store.close()
