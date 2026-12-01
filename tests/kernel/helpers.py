"""Explicit manifest fixtures for kernel contracts. 内核契约使用的显式清单测试夹具。"""

from axc_agent_engine.kernel import Plugin, parse_manifest


def make_plugin(identifier, setup, provides=(), requires=(), dependencies=()):
	manifest = parse_manifest(
		{
			"schema_version": 1,
			"id": "kernel_contract_fixture",
			"name": "Kernel contract fixture",
			"description": "Exercises service graph, ownership and failure contracts in kernel regression tests.",
			"version": "1.0.0",
			"entrypoints": {
				"test": {
					"id": identifier,
					"dependencies": list(dependencies),
					"provides": [key.name for key in provides],
					"requires": [key.name for key in requires],
				}
			},
		},
		"test",
	)
	return Plugin(manifest, setup, services=tuple(dict.fromkeys((*provides, *requires))))
