"""sessions configuration contract. sessions 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema

SESSIONS_CONFIG_SCHEMA = config_schema(
	"sessions",
	"会话操作",
	"让 Agent 读取、发送、停止和新建宿主会话。",
	[
		PluginConfigField(
			key="allow_create",
			label="允许新建会话",
			type="boolean",
			description="是否允许新建会话。",
			label_en="Allow create",
			default=True,
		),
		PluginConfigField(
			key="allow_operate",
			label="允许操作会话",
			type="boolean",
			description="是否允许发消息和停止运行；关闭时只能读取。",
			label_en="Allow operate",
			default=True,
		),
		PluginConfigField(
			key="cross_agent",
			label="允许跨 Agent",
			type="boolean",
			description="是否允许访问其他 Agent 的会话。",
			label_en="Cross agent",
			default=True,
		),
		PluginConfigField(
			key="max_depth",
			label="最大派活层数",
			type="integer",
			description="会话之间派活的最大嵌套层数。",
			label_en="Max depth",
			default=3,
		),
		PluginConfigField(
			key="max_active",
			label="最大同时派活",
			type="integer",
			description="一个会话同时派给多少个会话运行；由宿主原子校验。",
			label_en="Max active",
			default=16,
		),
		PluginConfigField(
			key="wait_timeout",
			label="等待超时",
			type="integer",
			description="session_wait 默认及最长等待秒数。",
			label_en="Wait timeout",
			default=30,
		),
		PluginConfigField(
			key="read_limit",
			label="读取条数上限",
			type="integer",
			description="session_read 单次最多读取的消息条数。",
			label_en="Read limit",
			default=50,
		),
		PluginConfigField(
			key="read_max_chars",
			label="读取字符上限",
			type="integer",
			description="session_read 单次返回的最大字符数。",
			label_en="Read max chars",
			default=20000,
		),
		PluginConfigField(
			key="max_wakeups",
			label="自动唤醒上限",
			type="integer",
			description="发起方因完成通知自动唤醒的最大次数；0 表示不限制。",
			label_en="Max wakeups",
			default=100,
		),
	],
	display_name_en="Session operations",
)
