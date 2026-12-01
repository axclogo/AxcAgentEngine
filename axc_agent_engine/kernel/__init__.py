"""Public plugin foundation contracts. 插件基座公共契约。"""

from axc_agent_engine.kernel.container import Kernel
from axc_agent_engine.kernel.contracts import Plugin, ServiceKey, resolve_interfaces
from axc_agent_engine.kernel.manifest import ManifestError, PluginManifest, load_manifest, parse_manifest
from axc_agent_engine.kernel.scope import Scope

__all__ = [
	"Kernel",
	"ManifestError",
	"Plugin",
	"PluginManifest",
	"Scope",
	"ServiceKey",
	"load_manifest",
	"parse_manifest",
	"resolve_interfaces",
]
