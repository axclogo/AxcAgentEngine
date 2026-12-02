"""Explicit optional composition. 显式可选装配。"""

from pathlib import Path

from axc_agent_engine.kernel import Plugin, load_manifest

from .contracts import INTERACTION
from .service import InteractionService


def interaction_plugin(driver, root, *, max_sessions=2):
	def setup(scope):
		service = InteractionService(driver, root, max_sessions=max_sessions)
		scope.before_close(service.close)
		scope.provide(INTERACTION, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(INTERACTION,))
