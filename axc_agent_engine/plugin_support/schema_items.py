"""Shared array-item schema factories. 共用数组元素 Schema 工厂。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField


def _string_item() -> PluginConfigField:
	return PluginConfigField(
		key="", label="文本项", type="string", description="数组中的文本项", label_en="String item"
	)


def _object_item(children: list[PluginConfigField] | None = None) -> PluginConfigField:
	return PluginConfigField(
		key="",
		label="对象项",
		type="object",
		description="数组中的对象项",
		label_en="Object item",
		children=children or [],
	)
