"""Expose existing reasoning loops to explicit development services. 将现有推理循环连接到显式开发服务。"""

from pathlib import Path

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.config_schema import config_schema
from axc_agent_engine.kernel import load_manifest

from .tools import CAPABILITIES, DECLARATIONS, KEYS, tools


class GameStudioPlugin(BasePlugin):
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), "behavior")
	services = KEYS
	config_schema = config_schema(manifest.id, manifest.name, manifest.description, [])
	tool_declarations = DECLARATIONS
	capability_declarations = CAPABILITIES
	supports_session_fork = False

	def initialize(self, config, plugin_ctx):
		super().initialize(config, plugin_ctx)
		self._services = {key: plugin_ctx.capabilities.require(key) for key in KEYS}

	def get_tools(self):
		return tools(self._services)

	def inject_context(self, exec_ctx, topic: str = "") -> str:
		return (
			"游戏制作使用现有 POR 规划与 ReAct/CodeAct 操作，EO 根据固定契约独立验收。"
			"先保存明确文件清单的源码版本；修改失败候选时创建新版本、新构建和新测试。"
			"浏览器每个 session_id 是独立玩家；复用原会话，不把新会话的截图冒充原会话状态。"
			"Godot 无头运行不能生成画面证据；需要画面时显式渲染。截图保存成功不代表画面质量通过。"
			"质量断言失败才修正；配置、工具、模型或验证器异常直接报告，不降级绕过。"
			"发布先准备固定文件，未知结果查询原 release_id，禁止盲目重复提交。"
			"停止自己启动的试玩和进程；候选提交不代表验收，只有任务 accepted 才报告已验收。"
		)
