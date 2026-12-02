"""Explicit optional composition. 显式可选装配。"""

from pathlib import Path

from axc_agent_engine.kernel import Plugin, load_manifest

from .contracts import RELEASES
from .service import ReleaseService


def release_plugin(root, publisher, *, allow_publish=False):
	def setup(scope):
		service = ReleaseService(root, publisher, allow_publish=allow_publish)
		scope.before_close(service.close)
		scope.provide(RELEASES, service)

	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "runtime")
	return Plugin(manifest, setup, services=(RELEASES,))
