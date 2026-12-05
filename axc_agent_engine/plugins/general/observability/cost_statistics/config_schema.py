"""cost_statistics configuration contract. cost_statistics 配置契约。"""

from axc_agent_engine.extensions.config_schema import config_schema

COST_STATISTICS_CONFIG_SCHEMA = config_schema(
	"cost_statistics",
	"成本统计",
	"统计模型输入与输出 token 用量。",
	[],
	display_name_en="Cost statistics",
)
