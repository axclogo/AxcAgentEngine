"""webfetch configuration contract. webfetch 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema
from axc_agent_engine.plugins.general.integration.webfetch.client import DEFAULT_USER_AGENT

WEBFETCH_CONFIG_SCHEMA = config_schema(
	"webfetch",
	"网页抓取",
	"配置网页请求超时、响应上限、重定向和正文外部化阈值。",
	[
		PluginConfigField(
			key="timeout",
			label="超时秒数",
			label_en="Timeout seconds",
			type="integer",
			default=30,
			description="单次抓取的总超时时间，范围 1–120 秒。",
		),
		PluginConfigField(
			key="max_bytes",
			label="响应字节上限",
			label_en="Maximum response bytes",
			type="integer",
			default=5 * 1024 * 1024,
			description="允许读取的最大响应字节数。",
		),
		PluginConfigField(
			key="max_redirects",
			label="最大重定向数",
			label_en="Maximum redirects",
			type="integer",
			default=10,
			description="手动跟随的最大重定向次数。",
		),
		PluginConfigField(
			key="inline_bytes",
			label="内联字节阈值",
			label_en="Inline byte threshold",
			type="integer",
			default=50 * 1024,
			description="超过该阈值、宿主提供 ArtifactStore 且存在可用附件读取工具时，将完整正文外部化。",
		),
		PluginConfigField(
			key="user_agent",
			label="User-Agent",
			type="string",
			default=DEFAULT_USER_AGENT,
			description="网页请求使用的 User-Agent。",
		),
	],
	display_name_en="Webfetch",
)
