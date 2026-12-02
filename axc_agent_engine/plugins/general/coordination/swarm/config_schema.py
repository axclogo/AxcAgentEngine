"""swarm configuration contract. swarm 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _string_item

SWARM_CONFIG_SCHEMA = config_schema(
	"swarm",
	"并行调度",
	"任务依赖图批量提交；并发与预算由宿主资源和任务契约控制。",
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
	],
	display_name_en="Swarm",
)
