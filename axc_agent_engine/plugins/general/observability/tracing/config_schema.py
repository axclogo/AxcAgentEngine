"""tracing configuration contract. tracing 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _string_item

TRACING_CONFIG_SCHEMA = config_schema(
	[
		PluginConfigField(
			key="output",
			label="输出",
			type="string",
			description="trace 输出目标。",
			label_en="Output",
			default="log",
			enum=["log", "store", "callback", "exporter"],
		),
		PluginConfigField(
			key="include_arguments",
			label="包含参数",
			type="boolean",
			description="span 中是否记录工具参数。",
			label_en="Include arguments",
			default=False,
		),
		PluginConfigField(
			key="include_result",
			label="包含结果",
			type="boolean",
			description="span 中是否记录工具结果。",
			label_en="Include result",
			default=False,
		),
		PluginConfigField(
			key="sample_rate",
			label="采样率",
			type="number",
			description="trace 采样率，范围 0 到 1。",
			label_en="Sample rate",
			default=1.0,
		),
		PluginConfigField(
			key="sample_errors",
			label="采样错误",
			type="boolean",
			description="是否强制采样错误 span。",
			label_en="Sample errors",
			default=True,
		),
		PluginConfigField(
			key="slow_span_ms",
			label="慢 Span 阈值",
			type="integer",
			description="达到该耗时毫秒数的 span 会被采样，0 表示关闭。",
			label_en="Slow span ms",
			default=0,
		),
		PluginConfigField(
			key="recent_limit",
			label="最近 Span 数",
			type="integer",
			description="内存中保留的最近 span 数。",
			label_en="Recent limit",
			default=200,
		),
		PluginConfigField(
			key="queue_limit",
			label="队列上限",
			type="integer",
			description="异步导出队列上限。",
			label_en="Queue limit",
			default=1000,
		),
		PluginConfigField(
			key="redact_keys",
			label="脱敏键",
			description="额外脱敏字段名；会与内置敏感键合并。",
			item_schema=_string_item(),
			label_en="Redact keys",
			type="array",
			default=[],
		),
		PluginConfigField(
			key="audit_mode",
			label="审计模式",
			type="boolean",
			description="是否以审计模式记录 trace。",
			label_en="Audit mode",
			default=False,
		),
	],
)
