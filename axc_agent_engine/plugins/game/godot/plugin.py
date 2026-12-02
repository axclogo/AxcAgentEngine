"""Explicit optional composition. 显式可选装配。"""

from pathlib import Path

from axc_agent_engine.kernel import Plugin, load_manifest
from axc_agent_engine.plugins.general.development.app_runtime.contracts import RUNTIME

from .contracts import GODOT
from .service import GodotService


def godot_plugin(executable, evidence_root):
	def setup(scope):
		service = GodotService(scope.require(RUNTIME), executable, evidence_root)
		scope.provide(GODOT, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(
		manifest,
		setup,
		services=(
			GODOT,
			RUNTIME,
		),
	)
