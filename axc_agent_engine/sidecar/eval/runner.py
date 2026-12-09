"""EvalRunner — 评估执行器"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from axc_agent_engine.extensions.errors import (
	ExecutionCancelledError,
	ExecutionError,
	LLMTimeoutError,
	ProviderAuthError,
	ProviderBadRequestError,
	ProviderContractError,
	ProviderError,
	ToolError,
)
from axc_agent_engine.extensions.events import Event, EventType
from axc_agent_engine.extensions.model_provider import LLMProvider
from axc_agent_engine.extensions.run_context import (
	call_context_factory,
	context_run_id,
	dict_or_empty,
	normalize_run_context,
	sync_run_id,
)
from axc_agent_engine.extensions.run_request import RunOptions

logger = logging.getLogger(__name__)

CaseOptionsFactory = Callable[["EvalCase", int], dict]

if TYPE_CHECKING:
	from axc_agent_engine.sidecar.eval.judge import LLMJudge
	from axc_agent_engine.sidecar.eval.store import AnnotationStore, EvalStore


@dataclass
class EvalCase:
	"""Evaluation case. 评估用例。"""

	input: str
	expected_output: str | None = None
	expected_tools: list[str] = field(default_factory=list)
	metadata: dict[str, Any] = field(default_factory=dict)
	case_id: str = ""


@dataclass
class EvalResult:
	"""Evaluation result. 评估结果。"""

	case_id: str
	input: str
	actual_output: str
	actual_tools: list[str] = field(default_factory=list)
	score: float = 0.0
	judge_reason: str = ""
	input_tokens: int = 0
	output_tokens: int = 0
	duration_ms: int = 0
	error: str = ""


@dataclass
class EvalDataset:
	"""Named collection of evaluation cases. 带名称的评测用例集合。"""

	suite_id: str
	cases: list[EvalCase] = field(default_factory=list)
	metadata: dict[str, Any] = field(default_factory=dict)


def _terminal_usage(event: Event, input_tokens: int, output_tokens: int) -> tuple[int, int]:
	if event.type not in {EventType.DONE, EventType.ERROR, EventType.CANCELLED}:
		return input_tokens, output_tokens
	usage = event.metadata.get("usage")
	if not isinstance(usage, dict):
		return input_tokens, output_tokens
	return usage.get("input_tokens", input_tokens), usage.get("output_tokens", output_tokens)


class EvalCaseExecutor:
	"""Runs one eval case and records output, tools, usage, and error. 运行一个评测用例，并记录输出、工具、usage 和错误。"""

	async def run(
		self,
		agent: Any,
		case: EvalCase,
		case_id: str,
		run_options: dict | None = None,
		metadata: dict | None = None,
	) -> EvalResult:
		start = time.time()
		actual_tools: list[str] = []
		actual_output = ""
		error = ""
		input_tokens = 0
		output_tokens = 0
		try:
			controls, attribution = normalize_run_context(run_options, metadata)
			identity = attribution.pop("run_id")
			options = RunOptions(**{**controls, "run_id": identity}, metadata=attribution)
			async for event in agent.stream_run(case.input, options=options):
				input_tokens, output_tokens = _terminal_usage(event, input_tokens, output_tokens)
				if event.type == EventType.TOOL_CALL:
					actual_tools.append(event.tool_name)
				elif event.type == EventType.DONE:
					actual_output = event.content
				elif event.type == EventType.COST_UPDATE:
					input_tokens = event.metadata.get("input_tokens", 0)
					output_tokens = event.metadata.get("output_tokens", 0)
				elif event.type == EventType.ERROR:
					error = event.content
				elif event.type == EventType.CANCELLED:
					raise ExecutionCancelledError(event.content or "cancelled")
		except (ExecutionCancelledError, ProviderAuthError, ProviderBadRequestError, ProviderContractError):
			raise
		except (ExecutionError, ProviderError, LLMTimeoutError, ToolError) as e:
			logger.exception("Agent execution failed")
			error = str(e)
		duration_ms = int((time.time() - start) * 1000)
		return EvalResult(
			case_id=case_id,
			input=case.input,
			actual_output=actual_output,
			actual_tools=actual_tools,
			input_tokens=input_tokens,
			output_tokens=output_tokens,
			duration_ms=duration_ms,
			error=error,
		)


class EvalScorer:
	"""Scores eval results with custom, LLM, or deterministic matching. 使用自定义、LLM 或确定性匹配为评测结果打分。"""

	async def score(
		self,
		case: EvalCase,
		result: EvalResult,
		judge: LLMJudge | None = None,
		custom_judge: Callable[[EvalCase, EvalResult], float] | None = None,
	) -> None:
		if result.error:
			result.score = 0.0
			return
		if custom_judge is not None:
			result.score = custom_judge(case, result)
		elif judge and case.expected_output:
			score, reason = await judge.judge(case, result)
			result.score = score
			result.judge_reason = reason
		else:
			result.score = self.auto_score(case, result)

	def auto_score(self, case: EvalCase, result: EvalResult) -> float:
		if result.error:
			return 0.0
		score = 0.0
		parts = 0
		if case.expected_output:
			parts += 1
			if result.actual_output.strip() == case.expected_output.strip():
				score += 1.0
		if case.expected_tools:
			parts += 1
			expected_set = set(case.expected_tools)
			actual_set = set(result.actual_tools)
			if expected_set.issubset(actual_set):
				score += 1.0
			elif expected_set & actual_set:
				score += len(expected_set & actual_set) / len(expected_set)
		if parts == 0:
			return 1.0 if not result.error else 0.0
		return score / parts


@dataclass(frozen=True)
class EvalRunContext:
	"""Base attribution and per-case context factories. 基础归属与逐用例上下文工厂。"""

	run_options: dict | None = None
	metadata: dict | None = None
	case_run_options: CaseOptionsFactory | None = None
	case_metadata: CaseOptionsFactory | None = None


@dataclass(frozen=True)
class EvalCaseContext:
	"""Normalized base options and case-specific factories. 规范化基础选项与用例工厂。"""

	base_run_options: dict
	base_metadata: dict
	case_run_options: CaseOptionsFactory | None
	case_metadata: CaseOptionsFactory | None


class EvalRunner:
	"""Evaluation runner. 评估执行器。"""

	def __init__(
		self,
		engine: Any,
		agent_name: str,
		store: EvalStore | None = None,
		annotation_store: AnnotationStore | None = None,
	) -> None:
		self._engine = engine
		self._agent_name = agent_name
		self._store = store
		self._annotation_store = annotation_store
		self._case_executor = EvalCaseExecutor()
		self._scorer = EvalScorer()

	async def run_cases(
		self,
		cases: list[EvalCase],
		judge_llm: LLMProvider | None = None,
		custom_judge: Callable[[EvalCase, EvalResult], float] | None = None,
		run_id: str = "",
		*,
		context: EvalRunContext | None = None,
	) -> list[EvalResult]:
		"""Run evaluation cases. 执行评估用例。"""
		context = context if context is not None else EvalRunContext()
		agent = self._engine.get_agent(self._agent_name)
		if not agent:
			raise ValueError(f"Agent '{self._agent_name}' 未找到")
		from axc_agent_engine.sidecar.eval.judge import LLMJudge

		judge = LLMJudge(judge_llm) if judge_llm is not None else None
		base_run_options = dict_or_empty(context.run_options, "run_options")
		base_metadata = dict_or_empty(context.metadata, "metadata")
		sync_run_id(base_run_options, base_metadata)
		base_run_id = context_run_id(base_run_options) or context_run_id(base_metadata)
		run_id = run_id or base_run_id or uuid.uuid4().hex[:12]
		if base_run_id:
			base_run_options["run_id"] = base_run_id
			base_metadata["run_id"] = base_run_id
		results = []
		for i, case in enumerate(cases):
			case_id = case.case_id or f"case_{i}"
			case = await self._apply_annotation(case, case_id)
			effective_options, effective_metadata = self._case_request_context(
				case=case,
				index=i,
				case_id=case_id,
				context=EvalCaseContext(
					base_run_options=base_run_options,
					base_metadata=base_metadata,
					case_run_options=context.case_run_options,
					case_metadata=context.case_metadata,
				),
			)
			result = await self._run_single(agent, case, case_id, effective_options, effective_metadata)
			await self._scorer.score(case, result, judge, custom_judge)
			results.append(result)
			if self._store is not None:
				await self._store.save_result(run_id, result)
		return results

	async def run_dataset(
		self,
		dataset: EvalDataset,
		judge_llm: LLMProvider | None = None,
		custom_judge: Callable[[EvalCase, EvalResult], float] | None = None,
		run_id: str = "",
		*,
		context: EvalRunContext | None = None,
	) -> list[EvalResult]:
		context = context if context is not None else EvalRunContext()
		if self._store is not None:
			for case in dataset.cases:
				await self._store.save_case(dataset.suite_id, case)
		return await self.run_cases(
			cases=dataset.cases,
			judge_llm=judge_llm,
			custom_judge=custom_judge,
			run_id=run_id or dataset.suite_id,
			context=context,
		)

	async def run_suite(
		self,
		suite_id: str,
		judge_llm: LLMProvider | None = None,
		custom_judge: Callable[[EvalCase, EvalResult], float] | None = None,
		run_id: str = "",
		*,
		context: EvalRunContext | None = None,
	) -> list[EvalResult]:
		context = context if context is not None else EvalRunContext()
		if self._store is None:
			raise ValueError("EvalStore is required to run a stored suite")
		cases = await self._store.list_cases(suite_id)
		return await self.run_cases(
			cases=cases,
			judge_llm=judge_llm,
			custom_judge=custom_judge,
			run_id=run_id or suite_id,
			context=context,
		)

	async def _run_single(
		self,
		agent: Any,
		case: EvalCase,
		case_id: str,
		run_options: dict,
		metadata: dict,
	) -> EvalResult:
		"""Run one evaluation case. 执行单个用例。"""
		return await self._case_executor.run(agent, case, case_id, run_options=run_options, metadata=metadata)

	@staticmethod
	def _auto_score(case: EvalCase, result: EvalResult) -> float:
		"""Automatic scoring: exact match plus tool match. 自动评分：精确匹配 + 工具匹配。"""
		return EvalScorer().auto_score(case, result)

	async def _apply_annotation(self, case: EvalCase, case_id: str) -> EvalCase:
		if self._annotation_store is None or case.expected_output:
			if not case.case_id:
				case.case_id = case_id
			return case
		reply = await self._annotation_store.get_reply(case_id)
		if not reply:
			if not case.case_id:
				case.case_id = case_id
			return case
		metadata = {**deepcopy(case.metadata), "annotation": deepcopy(reply.metadata)}
		return EvalCase(
			input=case.input,
			expected_output=reply.answer,
			expected_tools=list(case.expected_tools),
			metadata=metadata,
			case_id=case_id,
		)

	def _case_request_context(
		self, case: EvalCase, index: int, case_id: str, *, context: EvalCaseContext
	) -> tuple[dict, dict]:
		options = self._case_run_options(case, index, case_id, context.base_run_options, context.case_run_options)
		metadata = self._case_metadata(case, index, case_id, context.base_metadata, context.case_metadata)
		return normalize_run_context(options, metadata)

	def _case_run_options(
		self,
		case: EvalCase,
		index: int,
		case_id: str,
		base_run_options: dict,
		case_run_options: CaseOptionsFactory | None,
	) -> dict:
		case_options = call_context_factory(case_run_options, "case_run_options", case, index)
		options = {**base_run_options, **case_options}
		case_run_id = context_run_id(case_options)
		base_run_id = context_run_id(base_run_options)
		if base_run_id and not case_run_id:
			options["run_id"] = f"{base_run_id}:{case_id}"
		return options

	def _case_metadata(
		self,
		case: EvalCase,
		index: int,
		case_id: str,
		base_metadata: dict,
		case_metadata: CaseOptionsFactory | None,
	) -> dict:
		case_meta = call_context_factory(case_metadata, "case_metadata", case, index)
		defaults = {"sidecar": "eval", "eval_case_id": case_id, "eval_case_index": index}
		metadata = deepcopy(base_metadata)
		metadata.pop("run_id", None)
		return {**metadata, **defaults, **deepcopy(case_meta)}
