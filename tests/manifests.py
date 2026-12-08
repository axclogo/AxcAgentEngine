"""Explicit metadata for test behavior plugins. 测试行为插件的显式元数据。"""

from axc_agent_engine.kernel import PluginManifest, ServiceKey, parse_manifest


def behavior_manifest(
	identifier: str, *, name: str | None = None, dependencies=(), requires: tuple[ServiceKey, ...] = (), version="1.0.0"
) -> PluginManifest:
	return parse_manifest(
		{
			"schema_version": 1,
			"id": identifier,
			"name": name or identifier,
			"name_en": name or identifier,
			"description": "行为插件回归测试夹具。",
			"description_en": "Behavior fixture for regression tests.",
			"version": version,
			"entrypoints": {
				"behavior": {
					"id": identifier,
					"dependencies": list(dependencies),
					"provides": [],
					"requires": [key.name for key in requires],
				}
			},
		},
		entrypoint="behavior",
	)
