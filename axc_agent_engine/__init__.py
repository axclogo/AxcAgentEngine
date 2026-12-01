"""Generic plugin foundation public API. 通用插件基座公开接口。"""

from axc_agent_engine._version import __version__
from axc_agent_engine.kernel import Kernel, Plugin, PluginManifest, Scope, ServiceKey, load_manifest, parse_manifest

__all__ = [
	"Kernel",
	"Plugin",
	"PluginManifest",
	"Scope",
	"ServiceKey",
	"__version__",
	"load_manifest",
	"parse_manifest",
]
