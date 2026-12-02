"""post_process configuration contract. post_process 配置契约。"""

from axc_agent_engine.extensions.config_schema import PluginConfigField, config_schema

POST_PROCESS_CONFIG_SCHEMA = config_schema(
	"post_process",
	"执行后处理",
	"在最终输出校验前追加本次执行的统计信息。",
	[
		PluginConfigField(
			key="append_stats",
			label="追加统计",
			type="boolean",
			description="追加轮次与输入、输出 token 数。",
			label_en="Append stats",
			default=False,
		),
	],
	display_name_en="Post-process",
)
