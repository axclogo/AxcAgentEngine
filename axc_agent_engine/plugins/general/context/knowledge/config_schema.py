"""Explicit retrieval mode configuration. 显式检索模式配置。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema

RETRIEVAL_MODES = ("WenSuo-BGE", "External-Embedding")

KNOWLEDGE_CONFIG_SCHEMA = config_schema(
	"knowledge",
	"知识库",
	"选择文索 BGE 或外部向量模型；宿主统一挂载 knowledge.index。",
	[
		PluginConfigField(
			key="mode",
			label="检索方式",
			label_en="Retrieval mode",
			type="string",
			default="WenSuo-BGE",
			enum=list(RETRIEVAL_MODES),
			description="WenSuo-BGE 使用文索；External-Embedding 使用宿主选择的外部向量模型。",
		),
		PluginConfigField(
			key="namespace",
			label="命名空间",
			type="string",
			description="知识库命名空间。",
			label_en="Namespace",
			default="",
		),
		PluginConfigField(
			key="filters",
			label="默认过滤器",
			type="object",
			description="默认检索过滤器。",
			label_en="Filters",
			default={},
		),
		PluginConfigField(
			key="candidate_k",
			label="候选数量",
			type="integer",
			description="混合检索候选数量。",
			label_en="Candidate K",
			default=30,
		),
		PluginConfigField(
			key="include_trace",
			label="包含追踪",
			type="boolean",
			description="检索结果是否默认包含 trace 信息。",
			label_en="Include trace",
			default=False,
		),
	],
	display_name_en="Knowledge",
)
