"""hooks configuration contract. hooks 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _object_item

HOOKS_CONFIG_SCHEMA = config_schema(
	"hooks",
	"声明式钩子",
	"声明式配置 LLM、工具、错误、计划事件的规则。",
	[
		PluginConfigField(
			key="rules",
			label="规则",
			description="钩子规则列表。",
			item_schema=_object_item(
				[
					PluginConfigField(
						key="event",
						label="事件",
						type="string",
						description="触发事件。",
						label_en="Event",
						enum=[
							"pre_tool_call",
							"post_tool_call",
							"pre_llm_call",
							"on_error",
							"on_plan_created",
							"on_step_completed",
						],
					),
					PluginConfigField(
						key="condition",
						label="条件",
						type="string",
						description="安全表达式条件。",
						label_en="Condition",
						default="",
					),
					PluginConfigField(
						key="action",
						label="动作",
						type="string",
						description="满足条件后执行的动作。",
						label_en="Action",
						default="",
					),
					PluginConfigField(
						key="params",
						label="参数",
						type="object",
						description="动作参数。",
						label_en="Params",
						default={},
					),
				]
			),
			label_en="Rules",
			type="array",
			default=[],
		),
	],
	display_name_en="Hooks",
)
