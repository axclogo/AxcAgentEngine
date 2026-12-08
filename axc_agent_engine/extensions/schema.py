"""Agent YAML Schema 定义 + 全局枚举 + 核心数据结构"""

from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, Field

from axc_agent_engine.extensions.constants import DEFAULT_MAX_PARALLEL_TOOL_CALLS
from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.errors import InvalidArgumentError

if TYPE_CHECKING:
	from axc_agent_engine.extensions.tool_output import ToolOutput


class StepStatus(StrEnum):
	"""POR 步骤状态"""

	PENDING = "pending"
	RUNNING = "running"
	DONE = "done"
	FAILED = "failed"
	SKIPPED = "skipped"
	SUPERSEDED = "superseded"


class RiskLevel(StrEnum):
	"""Tool risk levels 工具风险等级"""

	SAFE = "safe"
	MODERATE = "moderate"
	DANGEROUS = "dangerous"
	BLOCKED = "blocked"


class PluginSignal(StrEnum):
	"""Signals exchanged between plugins. 插件通信信号。"""

	NONE = "none"
	STOP = "stop"
	WARN = "warn"
	SKIP = "skip"


class Capability(StrEnum):
	"""Tool capability classes for permission checks. 用于权限控制的工具能力分类。"""

	FILE_READ = "file_read"
	FILE_WRITE = "file_write"
	SHELL = "shell"
	PYTHON_EXEC = "python_exec"
	HTTP_REQUEST = "http_request"
	PIP_INSTALL = "pip_install"
	HUMAN_APPROVAL = "human_approval"
	KNOWLEDGE_SEARCH = "knowledge_search"
	AGENT_CALL = "agent_call"
	SESSION_READ = "session_read"
	SESSION_OPERATE = "session_operate"


# Tool definitions ── 工具定义 ──


@dataclass
class ToolExecution:
	"""Execution-only tool inputs; presentation belongs to ToolDeclaration. 工具执行输入，展示信息由工具声明负责。"""

	execute: Callable[..., Awaitable["ToolOutput"]] | None = None
	preview: Callable[..., Awaitable["ToolOutput"]] | None = None
	on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None
	ends_run: bool = False
	tracks_effects: bool = True
	orchestrates_tools: bool = False
	validate_arguments: Callable[[dict[str, Any]], Awaitable[None]] | None = None
	is_read_only: bool = False
	timeout: float | None = 120
	orchestration_timeout: Callable[[dict[str, Any]], float] | None = None
	deferred: bool = False


@dataclass
class ToolDefinition:
	"""Execution policy over one immutable tool declaration. 单份工具声明之上的执行策略。"""

	declaration: ToolDeclaration
	execute: Callable[..., Awaitable["ToolOutput"]] | None = None
	preview: Callable[..., Awaitable["ToolOutput"]] | None = None
	on_call: Callable[[dict[str, Any]], Awaitable[None]] | None = None
	ends_run: bool = False
	tracks_effects: bool = True
	orchestrates_tools: bool = False
	validate_arguments: Callable[[dict[str, Any]], Awaitable[None]] | None = None
	is_read_only: bool = False
	timeout: float | None = 120
	orchestration_timeout: Callable[[dict[str, Any]], float] | None = None
	deferred: bool = False

	def __post_init__(self) -> None:
		if not isinstance(self.declaration, ToolDeclaration):
			raise InvalidArgumentError("ToolDefinition requires a ToolDeclaration")
		self.declaration = deepcopy(self.declaration)

	@property
	def name(self) -> str:
		return self.declaration.name

	@property
	def display_name(self) -> str:
		return self.declaration.display_name

	@property
	def description(self) -> str:
		return self.declaration.description

	@property
	def parameters(self) -> dict[str, Any]:
		return self.declaration.parameters

	@property
	def capability(self) -> str:
		return self.declaration.capability

	@property
	def risk_level(self) -> str:
		return self.declaration.risk_level

	@classmethod
	def from_declaration(cls, declaration: ToolDeclaration, execution: ToolExecution) -> "ToolDefinition":
		return cls(
			declaration=declaration,
			execute=execution.execute,
			preview=execution.preview,
			on_call=execution.on_call,
			ends_run=execution.ends_run,
			tracks_effects=execution.tracks_effects,
			orchestrates_tools=execution.orchestrates_tools,
			validate_arguments=execution.validate_arguments,
			is_read_only=execution.is_read_only,
			timeout=execution.timeout,
			orchestration_timeout=execution.orchestration_timeout,
			deferred=execution.deferred,
		)

	def to_openai_schema(self) -> dict[str, Any]:
		"""Return a function schema for compatible chat APIs. 返回兼容聊天 API 使用的函数调用 schema。"""
		return {
			"type": "function",
			"function": {
				"name": self.name,
				"description": self.description,
				"parameters": deepcopy(self.parameters),
			},
		}


# ── LLM 标准化响应 ──


@dataclass
class LLMUsage:
	"""Token 用量统计。"""

	input_tokens: int = 0
	output_tokens: int = 0
	cached_tokens: int = 0


@dataclass
class LLMMessage:
	"""Normalized assistant message. 标准化 LLM assistant message。"""

	role: Literal["system", "developer", "user", "assistant", "tool"] = "assistant"
	content: str | list[dict[str, Any]] = ""
	tool_calls: list[dict[str, Any]] = field(default_factory=list)
	tool_call_id: str | None = None
	name: str | None = None
	raw: dict[str, Any] = field(default_factory=dict)

	def __post_init__(self) -> None:
		if self.role not in ("system", "developer", "user", "assistant", "tool"):
			raise InvalidArgumentError(f"Unsupported message role: {self.role!r}")
		self.tool_calls = deepcopy(self.tool_calls)

	def to_dict(self) -> dict[str, Any]:
		"""Convert to an assistant message for the execution loop. 转换成核心循环使用的内部 assistant message dict。"""
		d: dict[str, Any] = {"role": self.role, "content": self.content}
		if self.tool_calls:
			d["tool_calls"] = deepcopy(self.tool_calls)
		if self.tool_call_id is not None:
			d["tool_call_id"] = self.tool_call_id
		if self.name is not None:
			d["name"] = self.name
		return d


@dataclass
class LLMResponse:
	"""Normalized buffered model response. 标准化非流式 LLM 响应。"""

	message: LLMMessage = field(default_factory=LLMMessage)
	usage: LLMUsage = field(default_factory=LLMUsage)
	raw: Any = None


@dataclass
class LLMStreamChunk:
	"""Normalized stream chunk. 标准化流式 chunk。"""

	content_delta: str = ""
	thinking_delta: str = ""
	tool_call_delta: dict[str, Any] | None = None
	usage: LLMUsage | None = None
	finish_reason: str | None = None
	metadata: dict[str, Any] = field(default_factory=dict)
	raw: Any = None

	def __post_init__(self) -> None:
		self.tool_call_delta = deepcopy(self.tool_call_delta)
		self.metadata = deepcopy(self.metadata)


# ── Pydantic 配置模型 ──


class ConcurrencyRuntimeConfig(BaseModel):
	"""Optional runtime backpressure for one Agent. 单个 Agent 可选的运行限流配置。"""

	max_agent_concurrent_runs: int = Field(default=0, ge=0)
	max_session_concurrent_runs: int = Field(default=1, ge=0)
	queue_timeout: float = Field(default=0.0, ge=0)
	model_config = {"extra": "forbid"}


class RuntimeConfig(BaseModel):
	strategy: str = ""
	max_rounds: int = Field(default=500, ge=1, le=100000)
	thinking: str = Field(default="auto", pattern=r"^(auto|always|never)$")
	parallel_tool_calls: bool = True
	max_parallel_tool_calls: int = Field(default=DEFAULT_MAX_PARALLEL_TOOL_CALLS, ge=1, strict=True)
	human_in_the_loop: bool = False
	stream_idle_timeout: int = Field(default=60, ge=1)
	workspace: str = ""
	step_timeout: int = Field(default=300, ge=0)
	total_timeout: int = Field(default=600, ge=0)
	allowed_capabilities: list[str] = Field(default_factory=list)
	concurrency: ConcurrencyRuntimeConfig = Field(default_factory=ConcurrencyRuntimeConfig)
	model_config = {"extra": "forbid"}


class PluginConfig(BaseModel):
	"""Per-plugin configuration with plugin-defined fields. 单个插件配置（动态字段）"""

	enabled: bool = False
	model_config = {"extra": "allow"}


class AgentConfig(BaseModel):
	"""Agent YAML 顶层 Schema"""

	name: str
	description: str = ""
	runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
	system_prompt: str = ""
	system_prompt_file: str = ""
	plugins: dict[str, PluginConfig] = Field(default_factory=dict)
	model_config = {"extra": "forbid"}
