"""Explicit optional composition. 显式可选装配。"""

from pathlib import Path

from axc_agent_engine.kernel import Plugin, load_manifest

from .contracts import PROJECTS


def project_plugin(store):
	def setup(scope):
		scope.provide(PROJECTS, store)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(PROJECTS,))
