"""Typed Agent inspection results. 有类型的 Agent 检查结果。"""

from dataclasses import dataclass
from typing import Any

from axc_agent_engine.extensions.declarations import ToolDeclaration


@dataclass(frozen=True)
class StrategyDescription:
	name: str
	reason: str
	state_version: int
	settings: dict[str, Any]


@dataclass(frozen=True)
class ToolDescription:
	"""Complete declaration plus this Agent's authorization state. 完整工具声明及当前 Agent 的授权状态。"""

	declaration: ToolDeclaration
	plugin_name: str
	capability_allowed: bool | None
	deferred: bool


@dataclass(frozen=True)
class AgentDescription:
	name: str
	strategy: StrategyDescription
	plugins: tuple[str, ...]
	allowed_capabilities: tuple[str, ...]
	policy: str
	tools: tuple[ToolDescription, ...]


@dataclass(frozen=True)
class ToolCatalog:
	"""Read-only snapshot of an Agent's available tools. Agent 可用工具的只读快照。"""

	_items: tuple[ToolDescription, ...]

	def list_tools(self) -> tuple[ToolDescription, ...]:
		"""Return all descriptions without executing tools. 返回全部工具描述，不执行工具。"""
		return self._items

	def find_tool(self, name: str) -> ToolDescription | None:
		"""Return a description or None when absent. 查询工具描述，不存在时返回 None。"""
		from axc_agent_engine.extensions.run_request import require_identifier

		require_identifier(name, "tool name")
		return next((tool for tool in self._items if tool.declaration.name == name), None)

	def get_tool(self, name: str) -> ToolDescription:
		"""Return a description; absent names raise NotFoundError. 返回工具描述；不存在时抛 NotFoundError。"""
		from axc_agent_engine.extensions.errors import NotFoundError

		tool = self.find_tool(name)
		if tool is None:
			raise NotFoundError(f"Tool not found: {name}")
		return tool
