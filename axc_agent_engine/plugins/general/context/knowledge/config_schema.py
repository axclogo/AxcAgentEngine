"""knowledge configuration contract. knowledge 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugin_support.schema_items import _string_item

KNOWLEDGE_CONFIG_SCHEMA = config_schema(
	"knowledge",
	"知识库",
	"控制知识源加载、混合检索、过滤、重排和 query rewrite；外部资源通过 mounts 注入。",
	[
		PluginConfigField(
			key="sources",
			label="知识源",
			description="由插件导入的本地路径；同一资料挂载文索索引时留空。",
			item_schema=_string_item(),
			label_en="Sources",
			type="array",
			default=[],
		),
		PluginConfigField(
			key="chunk_size",
			label="切块大小",
			type="integer",
			description="插件导入文档的切块最大字符数；文索分块由文索配置控制。",
			label_en="Chunk size",
			default=512,
		),
		PluginConfigField(
			key="chunk_overlap",
			label="切块重叠",
			type="integer",
			description="插件导入文档的相邻切块重叠字符数。",
			label_en="Chunk overlap",
			default=50,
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
		PluginConfigField(
			key="metadata",
			label="默认元数据",
			type="object",
			description="导入知识源时附加的默认 metadata。",
			label_en="Metadata",
			default={},
		),
		PluginConfigField(
			key="rerank",
			label="重排",
			description="插件自建索引的重排配置；挂载索引自行负责排序。",
			children=[
				PluginConfigField(
					key="mode",
					label="模式",
					type="string",
					description="重排模式。外部 reranker 只能通过 mounts['knowledge.reranker'] 注入。",
					label_en="Mode",
					default="score",
					enum=["score", "llm"],
				)
			],
			label_en="Rerank",
			type="object",
			default={},
		),
		PluginConfigField(
			key="query_rewrite",
			label="查询改写",
			description="插件自建索引的查询改写配置。",
			children=[
				PluginConfigField(
					key="enabled",
					label="启用查询改写",
					type="boolean",
					description="是否使用 utility LLM 做查询改写。",
					label_en="Enabled",
					default=False,
				)
			],
			label_en="Query rewrite",
			type="object",
			default={},
		),
	],
	display_name_en="Knowledge",
)
