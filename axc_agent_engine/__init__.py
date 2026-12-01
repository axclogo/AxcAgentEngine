"""AxcAgentEngine — 纯 Agent 执行引擎框架。"""

from axc_agent_engine._version import __version__
from axc_agent_engine.agent import Agent, AgentDefinition, AgentResources, AgentScheduling
from axc_agent_engine.core.compaction import CompactionState
from axc_agent_engine.core.errors import ErrorCategory, ErrorEnvelope
from axc_agent_engine.core.events import Event, EventType
from axc_agent_engine.core.schema import Capability, LLMMessage, LLMResponse, LLMStreamChunk, LLMUsage, ToolDefinition
from axc_agent_engine.core.session import RewindResult
from axc_agent_engine.engine import AgentModels, AgentTemplate, Engine, EngineServices, EngineStorage
from axc_agent_engine.interaction import InteractionChannel, InteractionRequestClosedError
from axc_agent_engine.llm.config import LLMConfig
from axc_agent_engine.observability.audit import AuditEvent, AuditEventType, InMemoryAuditSink
from axc_agent_engine.plugins.base import BasePlugin
from axc_agent_engine.plugins.registry import PluginRegistry
from axc_agent_engine.runtime.checkpoint import (
	Checkpoint,
	CheckpointStatus,
	CheckpointStore,
	ForkCleanupResult,
	ForkedRun,
	ForkFailure,
	InMemoryCheckpointStore,
	fork_failure_of,
)
from axc_agent_engine.runtime.concurrency import ConcurrencyConfig, ExecutionLimiter, RateLimiter, SessionExecutionGate
from axc_agent_engine.runtime.input import InputProvider, InputProviderResult, PassthroughInputProvider
from axc_agent_engine.runtime.policy import CapabilityPolicyEvaluator, PolicyDecision, PolicyEvaluator, PolicyRequest
from axc_agent_engine.runtime.resources import (
	DuplicateResourceError,
	ResourceError,
	ResourceNotFoundError,
	ResourceRegistry,
	ResourceTypeError,
)
from axc_agent_engine.storage.artifact_store import ArtifactLifetime, ArtifactStore, InMemoryArtifactStore
from axc_agent_engine.tasks.runtime import TaskResources, TaskRuntime
from axc_agent_engine.tools.decorator import ToolOptions, tool
from axc_agent_engine.tools.file_change import FileChange
from axc_agent_engine.tools.tool_output import ToolArtifactRef, ToolOutput

__all__ = [
	"Agent",
	"AgentDefinition",
	"AgentModels",
	"AgentResources",
	"AgentScheduling",
	"AgentTemplate",
	"ArtifactLifetime",
	"ArtifactStore",
	"AuditEvent",
	"AuditEventType",
	"BasePlugin",
	"Capability",
	"CapabilityPolicyEvaluator",
	"Checkpoint",
	"CheckpointStatus",
	"CheckpointStore",
	"CompactionState",
	"ConcurrencyConfig",
	"DuplicateResourceError",
	"Engine",
	"EngineServices",
	"EngineStorage",
	"ErrorCategory",
	"ErrorEnvelope",
	"Event",
	"EventType",
	"ExecutionLimiter",
	"FileChange",
	"ForkCleanupResult",
	"ForkFailure",
	"ForkedRun",
	"InMemoryArtifactStore",
	"InMemoryAuditSink",
	"InMemoryCheckpointStore",
	"InputProvider",
	"InputProviderResult",
	"InteractionChannel",
	"InteractionRequestClosedError",
	"LLMConfig",
	"LLMMessage",
	"LLMResponse",
	"LLMStreamChunk",
	"LLMUsage",
	"PassthroughInputProvider",
	"PluginRegistry",
	"PolicyDecision",
	"PolicyEvaluator",
	"PolicyRequest",
	"RateLimiter",
	"ResourceError",
	"ResourceNotFoundError",
	"ResourceRegistry",
	"ResourceTypeError",
	"RewindResult",
	"SessionExecutionGate",
	"TaskResources",
	"TaskRuntime",
	"ToolArtifactRef",
	"ToolDefinition",
	"ToolOptions",
	"ToolOutput",
	"__version__",
	"fork_failure_of",
	"tool",
]
