"""reflexion configuration contract. reflexion 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema

REFLEXION_CONFIG_SCHEMA = config_schema(
	"reflexion",
	"自我反思",
	"每轮后基于工具调用进行自我反思。",
	[
		PluginConfigField(
			key="start_after_round",
			label="开始轮次",
			type="integer",
			description="从该轮次后开始反思。",
			label_en="Start after round",
			default=3,
		),
	],
	display_name_en="Reflexion",
)
