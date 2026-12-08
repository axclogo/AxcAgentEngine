"""Stable imports for application hosts. 应用宿主使用的统一稳定入口。"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, cast

from axc_agent_engine.adapters.commands._workspace import WorkspaceCommandExecutor
from axc_agent_engine.adapters.commands.program import LocalPythonProgramExecutor
from axc_agent_engine.adapters.llm.client import OpenAIClient
from axc_agent_engine.adapters.llm.config import LLMConfig
from axc_agent_engine.adapters.llm.rate_limited import RateLimitedProvider
from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.adapters.storage.audit import InMemoryAuditSink
from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.adapters.storage.git_workspaces import GitWorktreeProvider
from axc_agent_engine.adapters.storage.in_memory import (
	InMemoryKVStore,
	InMemoryMessageBus,
	InMemoryMessagePersistence,
	InMemorySpanStore,
	InMemoryVectorStore,
)
from axc_agent_engine.adapters.storage.memory_tasks import InMemoryTaskStore
from axc_agent_engine.adapters.storage.sqlite_tasks import SQLiteTaskStore
from axc_agent_engine.adapters.storage.task_artifacts import (
	FileTaskArtifactStore,
	InMemoryTaskArtifactStore,
)
from axc_agent_engine.bundles.builtin import (
	BuiltinToolsPlugin,
	CodeActPlugin,
	CollaborationPlugin,
	CompressPlugin,
	CostStatisticsPlugin,
	EOPlugin,
	GraphPlugin,
	HooksPlugin,
	HumanInTheLoopPlugin,
	KnowledgePlugin,
	MCPPlugin,
	MemoryPlugin,
	OutputFormatPlugin,
	PORPlugin,
	PostProcessPlugin,
	PTCPlugin,
	ReActPlugin,
	ReflexionPlugin,
	RepetitionGuardPlugin,
	RiskGuardPlugin,
	SafetyPlugin,
	SessionsPlugin,
	SkillPlugin,
	SwarmPlugin,
	TracingPlugin,
	WebFetchPlugin,
)
from axc_agent_engine.bundles.catalog import BUILTIN_PLUGINS
from axc_agent_engine.bundles.default import create_host as _compose_host
from axc_agent_engine.bundles.errors import RuntimeInitializationError
from axc_agent_engine.extensions.agent_description import (
	AgentDescription,
	StrategyDescription,
	ToolCatalog,
	ToolDescription,
)
from axc_agent_engine.extensions.agent_ports import (
	Agent,
	AgentTemplate,
)
from axc_agent_engine.extensions.agent_ports import Host as _RuntimeHost
from axc_agent_engine.extensions.artifacts import (
	ArtifactCollectionResult,
	ArtifactLifetime,
	ArtifactRead,
	ArtifactSearchMatch,
	ArtifactStats,
	ArtifactStore,
)
from axc_agent_engine.extensions.audit import AuditEvent, AuditEventType
from axc_agent_engine.extensions.checkpoint import (
	Checkpoint,
	CheckpointData,
	CheckpointStatus,
	CheckpointStore,
	CheckpointStoreStats,
	ForkCleanupResult,
	ForkedRun,
	ForkFailure,
	fork_failure_of,
)
from axc_agent_engine.extensions.commands import CommandExecutor, CommandResult, CommandSpec
from axc_agent_engine.extensions.compaction import CompactionState
from axc_agent_engine.extensions.config_validation import AgentConfigIssue
from axc_agent_engine.extensions.declarations import (
	CapabilityDeclaration,
	ConfigAvailability,
	PluginCategory,
	PluginDeclaration,
	ResourceAvailability,
	ToolDeclaration,
	ToolInvocation,
)
from axc_agent_engine.extensions.errors import (
	AxcError,
	ConfigError,
	ExecutionCancelledError,
	ExecutionError,
	ExecutionTimeoutError,
	HostActionRequiredError,
	InvalidArgumentError,
	LLMError,
	LLMTimeoutError,
	MaxRoundsError,
	MessageDeliveryCode,
	MessageDeliveryError,
	MissingServiceError,
	NotFoundError,
	PluginError,
	PluginInitError,
	PluginLoadError,
	ProviderAuthError,
	ProviderBadRequestError,
	ProviderContractError,
	ProviderError,
	RetryableProviderError,
	SchemaError,
	StateConflictError,
	ToolError,
)
from axc_agent_engine.extensions.events import (
	Event,
	EventType,
)
from axc_agent_engine.extensions.host import (
	ConcurrencyConfig,
	HostServices,
)
from axc_agent_engine.extensions.input import (
	InputProvider,
	InputProviderResult,
)
from axc_agent_engine.extensions.interaction import (
	ApprovalReply,
	ApprovalRequest,
	InteractionChannel,
	InteractionMessage,
	InteractionReply,
	InteractionRequestClosedError,
	InteractionTimeoutError,
	QuestionReply,
	QuestionRequest,
	RequestClosed,
	RunClosed,
)
from axc_agent_engine.extensions.model_provider import LLMProvider, ModelCallContext
from axc_agent_engine.extensions.models import AgentModels
from axc_agent_engine.extensions.policy import PolicyDecision, PolicyEvaluator, PolicyRequest
from axc_agent_engine.extensions.programs import ProgramExecutor, ProgramRequest, ProgramResult
from axc_agent_engine.extensions.resources import (
	DuplicateResourceError,
	ResourceError,
	ResourceNotFoundError,
	ResourceTypeError,
	UndeclaredResourceError,
)
from axc_agent_engine.extensions.run_request import (
	RunCancellation,
	RunOptions,
	SendMessageStatus,
)
from axc_agent_engine.extensions.schema import (
	LLMMessage,
	LLMResponse,
	LLMStreamChunk,
	LLMUsage,
)
from axc_agent_engine.extensions.session import (
	RewindResult,
	Session,
)
from axc_agent_engine.extensions.storage import (
	AuditSink,
	KVStore,
	MessageBus,
	MessagePersistence,
	SpanStore,
	VectorSearchMatch,
	VectorStore,
)
from axc_agent_engine.extensions.tool_call import ToolCallError, ToolCallOptions, ToolCallResult
from axc_agent_engine.extensions.tool_names import (
	ToolNameMappingConfig,
	ToolNameMappingError,
)
from axc_agent_engine.extensions.tool_output import ToolArtifactRef
from axc_agent_engine.kernel import Plugin as _Plugin
from axc_agent_engine.plugins.runtime.agent_runtime.registry import PluginRegistry
from axc_agent_engine.plugins.runtime.task_runtime.contracts import (
	Requirements,
	TaskRuntime,
)
from axc_agent_engine.plugins.runtime.task_runtime.errors import (
	CorrectableTaskError,
	InvalidTaskError,
	TaskConflictError,
	TaskError,
	TaskErrorCode,
	TaskExecutionError,
	TaskHostActionRequiredError,
	TaskNotFoundError,
	TaskWaitTimeoutError,
)
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	AcceptanceCheck,
	ArtifactRef,
	AttemptRecord,
	AttemptStatus,
	BranchReplacement,
	CandidateOutput,
	Constraint,
	ContextManifest,
	EffectObservation,
	EffectResolution,
	ExecutionPolicy,
	ReconciliationApproval,
	ReconciliationEvidence,
	ReconciliationProposal,
	ReconciliationRecord,
	ReconciliationRun,
	RequirementCheck,
	RequirementRef,
	RequirementRevision,
	RequirementVersion,
	SettlementStatus,
	TaskContract,
	TaskEffect,
	TaskEvent,
	TaskLease,
	TaskPage,
	TaskQuery,
	TaskRecord,
	TaskResult,
	TaskStatus,
	TaskSubmission,
	ToolObservation,
	VerificationRecord,
	WorkspaceRecord,
	WorkspaceSpec,
)
from axc_agent_engine.plugins.runtime.task_runtime.plugin import task_runtime_plugin
from axc_agent_engine.plugins.runtime.task_runtime.ports import (
	TaskArtifactStore,
	TaskStore,
	WorkspaceHandle,
	WorkspaceProvider,
)
from axc_agent_engine.plugins.runtime.task_runtime.resources import (
	TaskAgentResolver,
	TaskResources,
	TaskRunIdentity,
	TaskRunOptionsFactory,
)
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json
from axc_agent_engine.plugins.runtime.task_runtime.verification import (
	VerificationInput,
	Verifier,
	VerifierRegistry,
	result_hash,
)


class Host(_RuntimeHost, Protocol):
	"""Application host with typed optional task service. 具有明确类型任务服务的应用宿主。"""

	@property
	def tasks(self) -> TaskRuntime:
		"""Return TaskRuntime; missing task_runtime raises MissingServiceError. 返回任务服务；未挂载时明确报错，无副作用。"""
		...


def create_host(
	*,
	resources: dict[str, object] | None = None,
	concurrency: ConcurrencyConfig | None = None,
	plugin_registry: PluginRegistry | None = None,
	runtime_plugins: Sequence[_Plugin] = (),
	services: HostServices | None = None,
) -> Host:
	"""Create Host; validate mounted dependencies, retaining failed cleanup in RuntimeInitializationError. 创建宿主并校验依赖。"""
	return cast(
		Host,
		_compose_host(
			resources=resources,
			concurrency=concurrency,
			plugin_registry=plugin_registry,
			runtime_plugins=runtime_plugins,
			services=services,
		),
	)


__all__ = [  # noqa: RUF022
	# Selectable modes and program resources. / 可选模式与程序资源
	"CodeActPlugin",
	"EOPlugin",
	"LocalPythonProgramExecutor",
	"PTCPlugin",
	"ProgramExecutor",
	"ProgramRequest",
	"ProgramResult",
	# Create and manage a host. / 创建并管理宿主
	"create_host",
	"Host",
	# Hosts and execution. / 宿主与运行配置
	"Agent",
	"AgentTemplate",
	"HostServices",
	"ConcurrencyConfig",
	"RunOptions",
	"RunCancellation",
	"SendMessageStatus",
	"AgentDescription",
	"AgentConfigIssue",
	"StrategyDescription",
	"ToolDescription",
	"ToolCatalog",
	"ToolCallOptions",
	"ToolCallError",
	"ToolCallResult",
	"ConfigAvailability",
	"PluginCategory",
	"ResourceAvailability",
	"ToolInvocation",
	"UndeclaredResourceError",
	"PluginRegistry",
	"BUILTIN_PLUGINS",
	# Models and messages. / 模型与消息
	"LLMConfig",
	"OpenAIClient",
	"RateLimitedProvider",
	"LLMProvider",
	"ModelCallContext",
	"AgentModels",
	"LLMMessage",
	"LLMResponse",
	"LLMStreamChunk",
	"LLMUsage",
	"ToolNameMappingConfig",
	"Event",
	"EventType",
	# Sessions, forks and human interaction. / 会话、分叉与人工交互
	"Session",
	"RewindResult",
	"CompactionState",
	"Checkpoint",
	"CheckpointData",
	"CheckpointStoreStats",
	"CheckpointStatus",
	"CheckpointStore",
	"ForkedRun",
	"ForkFailure",
	"ForkCleanupResult",
	"fork_failure_of",
	"InteractionChannel",
	"InteractionMessage",
	"ApprovalRequest",
	"QuestionRequest",
	"RequestClosed",
	"RunClosed",
	"ApprovalReply",
	"QuestionReply",
	"InteractionReply",
	# Builtin behavior plugins. / 内置行为插件
	"BuiltinToolsPlugin",
	"CollaborationPlugin",
	"CompressPlugin",
	"CostStatisticsPlugin",
	"GraphPlugin",
	"HooksPlugin",
	"HumanInTheLoopPlugin",
	"KnowledgePlugin",
	"MCPPlugin",
	"MemoryPlugin",
	"OutputFormatPlugin",
	"PORPlugin",
	"PostProcessPlugin",
	"ReActPlugin",
	"ReflexionPlugin",
	"RepetitionGuardPlugin",
	"RiskGuardPlugin",
	"SafetyPlugin",
	"SessionsPlugin",
	"SkillPlugin",
	"SwarmPlugin",
	"TracingPlugin",
	"WebFetchPlugin",
	# Tasks and independent verification. / 任务与独立验收
	"task_runtime_plugin",
	"TaskRuntime",
	"Requirements",
	"TaskResources",
	"TaskAgentResolver",
	"TaskRunIdentity",
	"TaskRunOptionsFactory",
	"TaskStatus",
	"AttemptStatus",
	"SettlementStatus",
	"EffectResolution",
	"RequirementVersion",
	"RequirementCheck",
	"RequirementRef",
	"Constraint",
	"RequirementRevision",
	"ArtifactRef",
	"AcceptanceCheck",
	"ExecutionPolicy",
	"WorkspaceSpec",
	"WorkspaceRecord",
	"TaskContract",
	"CandidateOutput",
	"TaskResult",
	"TaskSubmission",
	"ContextManifest",
	"VerificationRecord",
	"TaskEffect",
	"ToolObservation",
	"ReconciliationEvidence",
	"EffectObservation",
	"ReconciliationProposal",
	"ReconciliationApproval",
	"ReconciliationRecord",
	"ReconciliationRun",
	"BranchReplacement",
	"AttemptRecord",
	"TaskRecord",
	"TaskQuery",
	"TaskPage",
	"TaskEvent",
	"TaskLease",
	"VerifierRegistry",
	"VerificationInput",
	"Verifier",
	"result_hash",
	"canonical_json",
	"TaskStore",
	"TaskArtifactStore",
	"WorkspaceProvider",
	"WorkspaceHandle",
	# Host resource implementations and protocols. / 宿主资源实现与协议
	"InMemoryTaskStore",
	"SQLiteTaskStore",
	"InMemoryTaskArtifactStore",
	"FileTaskArtifactStore",
	"GitWorktreeProvider",
	"InMemoryCheckpointStore",
	"InMemoryKVStore",
	"InMemoryMessagePersistence",
	"InMemorySpanStore",
	"InMemoryMessageBus",
	"InMemoryVectorStore",
	"InMemoryArtifactStore",
	"KVStore",
	"MessagePersistence",
	"SpanStore",
	"MessageBus",
	"AuditSink",
	"VectorStore",
	"VectorSearchMatch",
	"ArtifactStore",
	"ArtifactLifetime",
	"ArtifactStats",
	"ArtifactCollectionResult",
	"ArtifactRead",
	"ArtifactSearchMatch",
	"ToolArtifactRef",
	"PolicyEvaluator",
	"PolicyRequest",
	"PolicyDecision",
	"AuditEvent",
	"AuditEventType",
	"InMemoryAuditSink",
	"WorkspaceCommandExecutor",
	"ToolDeclaration",
	"CapabilityDeclaration",
	"PluginDeclaration",
	"CommandExecutor",
	"CommandSpec",
	"CommandResult",
	"InputProvider",
	"InputProviderResult",
	# Unified public exceptions. / 统一异常
	"AxcError",
	"InvalidArgumentError",
	"NotFoundError",
	"StateConflictError",
	"MessageDeliveryCode",
	"MessageDeliveryError",
	"HostActionRequiredError",
	"MissingServiceError",
	"ConfigError",
	"SchemaError",
	"PluginError",
	"PluginLoadError",
	"PluginInitError",
	"LLMError",
	"ProviderError",
	"RetryableProviderError",
	"ProviderAuthError",
	"ProviderBadRequestError",
	"ProviderContractError",
	"LLMTimeoutError",
	"ExecutionError",
	"MaxRoundsError",
	"ExecutionCancelledError",
	"ExecutionTimeoutError",
	"ToolError",
	"ResourceError",
	"ResourceNotFoundError",
	"ResourceTypeError",
	"DuplicateResourceError",
	"ToolNameMappingError",
	"InteractionRequestClosedError",
	"InteractionTimeoutError",
	"RuntimeInitializationError",
	"TaskErrorCode",
	"TaskError",
	"InvalidTaskError",
	"TaskNotFoundError",
	"TaskConflictError",
	"TaskHostActionRequiredError",
	"TaskWaitTimeoutError",
	"CorrectableTaskError",
	"TaskExecutionError",
]
