"""output_format configuration contract. output_format 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema

OUTPUT_FORMAT_CONFIG_SCHEMA = config_schema(
	"output_format",
	"输出格式",
	"结果结构化、约束校验和自动修复配置。",
	[
		PluginConfigField(
			key="type",
			label="类型",
			type="string",
			description="输出格式类型。",
			label_en="Type",
			default="",
			enum=["", "json_schema", "markdown", "text"],
		),
		PluginConfigField(
			key="schema",
			label="Schema",
			type="object",
			description="JSON Schema 或结构化输出契约。",
			label_en="Schema",
			default={},
		),
		PluginConfigField(
			key="template", label="模板", type="string", description="输出模板文本。", label_en="Template", default=""
		),
		PluginConfigField(
			key="constraints",
			label="约束",
			type="string",
			description="输出必须满足的额外约束。",
			label_en="Constraints",
			default="",
		),
		PluginConfigField(
			key="strict",
			label="严格模式",
			type="boolean",
			description="是否严格执行输出校验。",
			label_en="Strict",
			default=False,
		),
		PluginConfigField(
			key="auto_repair",
			label="自动修复",
			type="boolean",
			description="校验失败时是否尝试自动修复。",
			label_en="Auto repair",
			default=True,
		),
		PluginConfigField(
			key="repair_attempts",
			label="修复次数",
			type="integer",
			description="自动修复最大尝试次数。",
			label_en="Repair attempts",
			default=1,
		),
		PluginConfigField(
			key="repair_timeout",
			label="修复超时",
			type="number",
			description="单次修复超时秒数。",
			label_en="Repair timeout",
			default=30,
		),
		PluginConfigField(
			key="max_output_chars",
			label="最大输出字符",
			type="integer",
			description="最终输出字符上限，0 表示不限制。",
			label_en="Max output chars",
			default=0,
		),
		PluginConfigField(
			key="schema_id",
			label="Schema ID",
			type="string",
			description="Schema 标识。",
			label_en="Schema ID",
			default="",
		),
		PluginConfigField(
			key="schema_version",
			label="Schema 版本",
			type="string",
			description="Schema 版本。",
			label_en="Schema version",
			default="",
		),
	],
	display_name_en="Output format",
)
