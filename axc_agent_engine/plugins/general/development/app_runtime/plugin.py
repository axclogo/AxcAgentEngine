"""Explicit optional composition. 显式可选装配。"""

from pathlib import Path

from axc_agent_engine.kernel import Plugin, load_manifest

from .contracts import RUNTIME
from .service import AppRuntime


def runtime_plugin(root, driver, commands, *, max_processes=1):
	def setup(scope):
		service = AppRuntime(root, driver, commands, max_processes=max_processes)
		scope.before_close(service.close)
		scope.provide(RUNTIME, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(RUNTIME,))
