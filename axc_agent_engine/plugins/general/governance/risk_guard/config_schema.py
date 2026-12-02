"""risk_guard configuration contract. risk_guard 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _object_item

RISK_GUARD_CONFIG_SCHEMA = config_schema(
	"risk_guard",
	"风险分级",
	"为工具调用应用自定义风险规则。",
	[
		PluginConfigField(
			key="rules",
			label="规则",
			description="自定义风险规则列表。",
			item_schema=_object_item(),
			label_en="Rules",
			type="array",
			default=[],
		),
	],
	display_name_en="Risk guard",
)
