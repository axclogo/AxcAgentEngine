"""Evaluation framework. 评估框架。"""

from axc_agent_engine.extensions.model_provider import EmbeddingProvider
from axc_agent_engine.sidecar.eval.judge import LLMJudge
from axc_agent_engine.sidecar.eval.matcher import AnnotationMatch, AnnotationMatcher
from axc_agent_engine.sidecar.eval.report import EvalReport, generate_report
from axc_agent_engine.sidecar.eval.runner import (
	CaseOptionsFactory,
	EvalCase,
	EvalDataset,
	EvalResult,
	EvalRunContext,
	EvalRunner,
)
from axc_agent_engine.sidecar.eval.store import (
	AnnotationReply,
	AnnotationStore,
	EvalStore,
	InMemoryAnnotationStore,
	InMemoryEvalStore,
)

__all__ = [
	"AnnotationMatch",
	"AnnotationMatcher",
	"AnnotationReply",
	"AnnotationStore",
	"CaseOptionsFactory",
	"EmbeddingProvider",
	"EvalCase",
	"EvalDataset",
	"EvalReport",
	"EvalResult",
	"EvalRunContext",
	"EvalRunner",
	"EvalStore",
	"InMemoryAnnotationStore",
	"InMemoryEvalStore",
	"LLMJudge",
	"generate_report",
]
