"""collaboration configuration contract. collaboration 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _string_item

COLLABORATION_CONFIG_SCHEMA = config_schema(
	"collaboration",
	"Agent 协作",
	"基于持久任务契约的 Agent 委派。",
	[
		PluginConfigField(
			key="allowed_agents",
			label="允许 Agent",
			description="允许委派的 Agent；空列表表示不限制。",
			item_schema=_string_item(),
			type="array",
			default=[],
		),
		PluginConfigField(
			key="denied_agents",
			label="拒绝 Agent",
			description="禁止委派的 Agent。",
			item_schema=_string_item(),
			type="array",
			default=[],
		),
		PluginConfigField(
			key="expose_agent_list",
			label="暴露 Agent 列表",
			type="boolean",
			description="是否提供 agent_list。",
			default=True,
		),
	],
	display_name_en="Collaboration",
)
