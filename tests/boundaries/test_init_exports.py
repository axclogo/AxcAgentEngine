"""Tests for #33 __init__.py minimal public API."""

import ast
import importlib.util
from pathlib import Path

import axc_agent_engine

ROOT = Path(__file__).resolve().parents[2]


class TestMinimalExports:
	def test_all_list_minimal(self):
		expected = {
			"AgentDefinition",
			"AgentResources",
			"AgentScheduling",
			"EngineServices",
			"EngineStorage",
			"ArtifactLifetime",
			"ToolOptions",
			"Engine",
			"FileChange",
			"CompactionState",
			"TaskResources",
			"TaskRuntime",
			"AgentModels",
			"AgentTemplate",
			"LLMConfig",
			"Agent",
			"Event",
			"EventType",
			"BasePlugin",
			"ToolDefinition",
			"tool",
			"ConcurrencyConfig",
			"ExecutionLimiter",
			"RateLimiter",
			"SessionExecutionGate",
			"LLMMessage",
			"LLMUsage",
			"LLMResponse",
			"LLMStreamChunk",
			"Capability",
			"ToolOutput",
			"ToolArtifactRef",
			"ArtifactStore",
			"InMemoryArtifactStore",
			"AuditEvent",
			"AuditEventType",
			"InMemoryAuditSink",
			"ErrorEnvelope",
			"ErrorCategory",
			"Checkpoint",
			"CheckpointStatus",
			"CheckpointStore",
			"ForkCleanupResult",
			"ForkFailure",
			"ForkedRun",
			"InMemoryCheckpointStore",
			"CapabilityPolicyEvaluator",
			"PolicyDecision",
			"PolicyEvaluator",
			"PolicyRequest",
			"InputProviderResult",
			"InteractionChannel",
			"InteractionRequestClosedError",
			"InputProvider",
			"PassthroughInputProvider",
			"ResourceRegistry",
			"ResourceError",
			"ResourceNotFoundError",
			"ResourceTypeError",
			"RewindResult",
			"DuplicateResourceError",
			"PluginRegistry",
			"__version__",
			"fork_failure_of",
		}
		assert set(axc_agent_engine.__all__) == expected

	def test_no_tool_result_in_top_level(self):
		assert not hasattr(axc_agent_engine, "ToolResult")

	def test_no_multi_agent_session_in_top_level(self):
		assert not hasattr(axc_agent_engine, "MultiAgentSession")

	def test_no_openai_client_in_top_level(self):
		assert not hasattr(axc_agent_engine, "OpenAIClient")

	def test_no_eval_runner_in_top_level(self):
		assert not hasattr(axc_agent_engine, "EvalRunner")

	def test_no_shared_context_in_top_level(self):
		assert not hasattr(axc_agent_engine, "SharedContext")

	def test_no_step_status_in_top_level(self):
		assert not hasattr(axc_agent_engine, "StepStatus")

	def test_no_session_mode_in_top_level(self):
		assert not hasattr(axc_agent_engine, "SessionMode")

	def test_no_usage_in_top_level(self):
		assert not hasattr(axc_agent_engine, "Usage")

	def test_no_sandbox_types_in_top_level(self):
		assert not hasattr(axc_agent_engine, "CommandSpec")
		assert not hasattr(axc_agent_engine, "LocalSubprocessExecutor")

	def test_no_sandbox_facade(self):
		assert importlib.util.find_spec("axc_agent_engine.runtime.sandbox") is None

	def test_engine_importable(self):
		assert axc_agent_engine.Engine is not None

	def test_agent_importable(self):
		assert axc_agent_engine.Agent is not None

	def test_event_importable(self):
		assert axc_agent_engine.Event is not None

	def test_base_plugin_importable(self):
		assert axc_agent_engine.BasePlugin is not None

	def test_tool_definition_importable(self):
		assert axc_agent_engine.ToolDefinition is not None

	def test_tool_decorator_importable(self):
		assert callable(axc_agent_engine.tool)

	def test_version_string(self):
		assert isinstance(axc_agent_engine.__version__, str)
		assert len(axc_agent_engine.__version__) > 0


def test_package_init_files_only_export_symbols():
	offenders = []
	for path in sorted((ROOT / "axc_agent_engine").rglob("__init__.py")):
		tree = ast.parse(path.read_text(encoding="utf-8"))
		for node in tree.body:
			if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
				continue
			if isinstance(node, (ast.Import, ast.ImportFrom)):
				continue
			if isinstance(node, ast.Assign):
				names = [target.id for target in node.targets if isinstance(target, ast.Name)]
				if names == ["__all__"]:
					continue
			offenders.append(f"{path.relative_to(ROOT)}:{node.lineno} {type(node).__name__}")
	assert offenders == []
