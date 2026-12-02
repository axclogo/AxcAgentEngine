"""safety configuration contract. safety 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema

SAFETY_CONFIG_SCHEMA = config_schema(
	"safety",
	"安全防护",
	"输入清洗、提示注入检测和工具输出脱敏。",
	[
		PluginConfigField(
			key="prompt_injection",
			label="提示注入检测",
			type="boolean",
			description="是否启用提示注入检测。",
			label_en="Prompt injection",
			default=True,
		),
		PluginConfigField(
			key="pii_masking",
			label="PII 脱敏",
			type="boolean",
			description="是否对工具输出做敏感信息脱敏。",
			label_en="PII masking",
			default=False,
		),
		PluginConfigField(
			key="input_sanitize",
			label="输入清洗",
			type="boolean",
			description="是否清洗用户输入中的标签和过长内容。",
			label_en="Input sanitize",
			default=True,
		),
	],
	display_name_en="Safety",
)
