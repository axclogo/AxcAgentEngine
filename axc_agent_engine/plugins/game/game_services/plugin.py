"""Explicit optional composition. 显式可选装配。"""

from pathlib import Path

from axc_agent_engine.kernel import Plugin, load_manifest

from .contracts import GAME_DATA


def game_data_plugin(store):
	def setup(scope):
		scope.provide(GAME_DATA, store)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(GAME_DATA,))
