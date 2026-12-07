"""human_in_the_loop configuration contract. human_in_the_loop 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _string_item

HUMAN_IN_THE_LOOP_CONFIG_SCHEMA = config_schema(
	"human_in_the_loop",
	"人工审批",
	"危险工具调用审批和 ask_human 工具配置。",
	[
		PluginConfigField(
			key="risk_threshold",
			label="风险阈值",
			type="string",
			description="达到该风险等级时请求人工审批。",
			label_en="Risk threshold",
			default="dangerous",
			enum=["safe", "moderate", "dangerous", "blocked"],
		),
		PluginConfigField(
			key="approval_timeout",
			label="审批超时",
			type="integer",
			description="等待危险工具人工审批的秒数。",
			label_en="Approval timeout",
			default=300,
		),
		PluginConfigField(
			key="ask_human_timeout",
			label="人工应答超时",
			type="integer",
			description="ask_human 等待回复的秒数；超时后跳过待确认事项并继续执行。",
			label_en="Ask human timeout",
			default=60,
		),
		PluginConfigField(
			key="auto_approve",
			label="自动批准工具",
			description="无需审批的工具名列表。",
			item_schema=_string_item(),
			label_en="Auto approve",
			type="array",
			default=[],
		),
		PluginConfigField(
			key="ask_human",
			label="启用询问工具",
			type="boolean",
			description="是否暴露 ask_human 工具。",
			label_en="Ask human",
			default=True,
		),
	],
	display_name_en="Human in the loop",
)
