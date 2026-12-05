"""repetition_guard configuration contract. repetition_guard 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _object_item, _string_item

REPETITION_GUARD_CONFIG_SCHEMA = config_schema(
	"repetition_guard",
	"重复防护",
	"检测重复工具调用、重复回复和重复工具结果。",
	[
		PluginConfigField(
			key="rules",
			label="规则",
			description="重复检测规则列表。",
			item_schema=_object_item(
				[
					PluginConfigField(
						key="type",
						label="类型",
						type="string",
						description="规则类型。",
						required=True,
						label_en="Type",
						enum=["same_call", "same_tool", "total_tool", "response_pattern", "result_pattern"],
					),
					PluginConfigField(
						key="limit",
						label="限制",
						type="integer",
						description="触发重复防护的次数阈值。",
						label_en="Limit",
						default=None,
					),
					PluginConfigField(
						key="pattern",
						label="模式",
						type="string",
						description="响应或结果匹配用正则。",
						label_en="Pattern",
						default=None,
					),
				]
			),
			label_en="Rules",
			default=[
				{"type": "same_call", "limit": 3},
				{"type": "same_tool", "limit": 20},
				{"type": "total_tool", "limit": 100},
			],
			type="array",
		),
		PluginConfigField(
			key="enable_text_repetition",
			label="文本重复检测",
			type="boolean",
			description="是否检测 LLM 文案和工具结果文本重复。",
			label_en="Enable text repetition",
			default=True,
		),
		PluginConfigField(
			key="tool_allowlist",
			label="工具白名单",
			description="只对这些工具启用重复检测；为空表示所有工具。",
			item_schema=_string_item(),
			label_en="Tool allowlist",
			type="array",
			default=[],
		),
		PluginConfigField(
			key="tool_overrides",
			label="工具覆盖",
			type="object",
			description="按工具名覆盖 same_call/same_tool/total_tool 阈值。",
			label_en="Tool overrides",
			default={},
		),
	],
	display_name_en="Repetition guard",
)
