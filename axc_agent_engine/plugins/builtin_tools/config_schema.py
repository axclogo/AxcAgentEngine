"""builtin_tools configuration contract. builtin_tools 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _string_item

BUILTIN_TOOLS_CONFIG_SCHEMA = config_schema(
	"builtin_tools",
	"内置工具",
	"声明内置工具加载列表和延迟加载列表。",
	[
		PluginConfigField(
			key="diff_max_bytes",
			label="差异字节上限",
			type="integer",
			description="文件差异 UTF-8 字节上限。",
			default=204800,
		),
		PluginConfigField(
			key="load",
			label="加载工具",
			description="要加载的内置工具名列表；为空时加载默认工具集。",
			item_schema=_string_item(),
			label_en="Load tools",
			type="array",
			default=[],
		),
		PluginConfigField(
			key="defer",
			label="延迟工具",
			description="通过 tool_search 按需激活的工具名列表。",
			item_schema=_string_item(),
			label_en="Deferred tools",
			type="array",
			default=[],
		),
	],
	display_name_en="Builtin tools",
)
