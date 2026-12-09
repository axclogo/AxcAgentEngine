import pytest

from axc_agent_engine.extensions.errors import ExecutionCancelledError, ExecutionError
from axc_agent_engine.extensions.events import Event, EventType
from axc_agent_engine.sidecar.eval import (
	AnnotationMatcher,
	AnnotationReply,
	EvalCase,
	EvalDataset,
	EvalResult,
	EvalRunContext,
	EvalRunner,
	InMemoryAnnotationStore,
	InMemoryEvalStore,
	LLMJudge,
	generate_report,
)
from axc_agent_engine.sidecar.eval.runner import EvalCaseExecutor, EvalScorer


class FakeAgent:
	def __init__(self):
		self.calls = []

	async def stream_run(self, message, **kwargs):
		self.calls.append({"message": message, **kwargs})
		from axc_agent_engine.extensions.events import Event

		yield Event.done(f"answer:{message}")


class FakeEngine:
	def __init__(self):
		self.agent = FakeAgent()

	def get_agent(self, name):
		return self.agent if name == "agent" else None


async def test_eval_store_annotation_and_dataset_runner():
	store = InMemoryEvalStore()
	annotations = InMemoryAnnotationStore()
	await annotations.save_reply(AnnotationReply(case_id="c1", answer="answer:hello"))
	runner = EvalRunner(FakeEngine(), "agent", store=store, annotation_store=annotations)
	dataset = EvalDataset("suite", [EvalCase(input="hello", case_id="c1")])

	results = await runner.run_dataset(dataset, run_id="run")

	assert len(results) == 1
	assert results[0].score == 1.0
	assert (await store.list_cases("suite"))[0].case_id == "c1"
	assert (await store.list_results("run"))[0].actual_output == "answer:hello"


async def test_eval_runner_propagates_cancelled_terminal_event():
	class CancelledAgent:
		async def stream_run(self, message, **kwargs):
			yield Event.cancelled("user cancelled")

	class Host:
		def get_agent(self, name):
			return CancelledAgent()

	with pytest.raises(ExecutionCancelledError, match="user cancelled"):
		await EvalRunner(Host(), "agent").run_cases([EvalCase(input="hello", case_id="c1")])


async def test_eval_runner_error_terminal_event_cannot_receive_full_credit():
	class ErrorAgent:
		async def stream_run(self, message, **kwargs):
			yield Event.done("expected")
			yield Event(EventType.ERROR, content="failed")

	result = await EvalCaseExecutor().run(ErrorAgent(), EvalCase(input="hello", expected_output="expected"), "c1")
	assert result.error == "failed"
	assert EvalScorer().auto_score(EvalCase(input="hello", expected_output="expected"), result) == 0.0


async def test_eval_runner_prefers_terminal_usage_over_cost_update():
	class UsageAgent:
		async def stream_run(self, message, **kwargs):
			yield Event.cost_update(2, 3)
			yield Event(EventType.DONE, content="ok", metadata={"usage": {"input_tokens": 7, "output_tokens": 8}})

	result = await EvalCaseExecutor().run(UsageAgent(), EvalCase(input="hello"), "c1")
	assert (result.input_tokens, result.output_tokens) == (7, 8)


async def test_annotation_reply_copies_metadata_at_store_boundary():
	metadata = {"label": {"value": "original"}}
	reply = AnnotationReply(case_id="c1", answer="answer", metadata=metadata)
	store = InMemoryAnnotationStore()
	await store.save_reply(reply)

	metadata["label"]["value"] = "mutated"
	reply.metadata["label"]["value"] = "mutated"

	stored = await store.get_reply("c1")
	assert stored.metadata == {"label": {"value": "original"}}


async def test_eval_runner_copies_annotation_metadata():
	annotations = InMemoryAnnotationStore()
	reply_metadata = {"label": {"value": "original"}}
	await annotations.save_reply(AnnotationReply(case_id="c1", answer="answer:hello", metadata=reply_metadata))
	runner = EvalRunner(FakeEngine(), "agent", annotation_store=annotations)
	case = EvalCase(input="hello", case_id="c1", metadata={"case": {"value": "original"}})

	annotated = await runner._apply_annotation(case, "c1")
	case.metadata["case"]["value"] = "mutated"
	reply_metadata["label"]["value"] = "mutated"

	assert annotated.metadata == {
		"case": {"value": "original"},
		"annotation": {"label": {"value": "original"}},
	}


async def test_eval_runner_passes_run_request_context_per_case():
	engine = FakeEngine()
	runner = EvalRunner(engine, "agent")
	cases = [
		EvalCase(input="a", case_id="c1", metadata={"judge_only": True}),
		EvalCase(input="b"),
	]

	await runner.run_cases(
		cases=cases,
		context=EvalRunContext(
			run_options={"run_id": "batch", "stream_idle_timeout": 9},
			metadata={"external_trace_id": "trace-1001", "tenant": "t1"},
			case_run_options=lambda case, index: {"run_id": "explicit-c1"} if index == 0 else {"stream": False},
			case_metadata=lambda case, index: {"eval_case_id": "override-c1"} if index == 0 else {"case_tag": "second"},
		),
	)

	first, second = engine.agent.calls
	assert first["options"].run_id == "explicit-c1"
	assert first["options"].stream_idle_timeout == 9
	assert first["options"].metadata["external_trace_id"] == "trace-1001"
	assert first["options"].metadata["sidecar"] == "eval"
	assert first["options"].metadata["eval_case_id"] == "override-c1"
	assert "judge_only" not in first["options"].metadata
	assert second["options"].run_id == "batch:case_1"
	assert second["options"].stream is False
	assert second["options"].metadata["eval_case_id"] == "case_1"
	assert second["options"].metadata["eval_case_index"] == 1
	assert second["options"].metadata["case_tag"] == "second"


async def test_eval_runner_derives_case_run_id_from_metadata_run_id():
	engine = FakeEngine()
	runner = EvalRunner(engine, "agent")

	await runner.run_cases(
		cases=[EvalCase(input="a", case_id="c1")], context=EvalRunContext(metadata={"run_id": "batch", "tenant": "t1"})
	)

	call = engine.agent.calls[0]
	assert call["options"].run_id == "batch:c1"
	assert call["options"].run_id == "batch:c1"
	assert call["options"].metadata["tenant"] == "t1"


async def test_eval_runner_honors_explicit_case_metadata_run_id():
	engine = FakeEngine()
	runner = EvalRunner(engine, "agent")

	await runner.run_cases(
		cases=[EvalCase(input="a", case_id="c1")],
		context=EvalRunContext(
			run_options={"stream": False}, case_metadata=lambda case, index: {"run_id": "case-meta"}
		),
	)

	call = engine.agent.calls[0]
	assert call["options"].stream is False
	assert call["options"].run_id == "case-meta"


async def test_eval_runner_rejects_case_run_id_conflict():
	import pytest

	runner = EvalRunner(FakeEngine(), "agent")
	with pytest.raises(ValueError, match="run_options.run_id conflicts with metadata.run_id"):
		await runner.run_cases(
			cases=[EvalCase(input="a", case_id="c1")],
			context=EvalRunContext(
				case_run_options=lambda case, index: {"run_id": "option"},
				case_metadata=lambda case, index: {"run_id": "metadata"},
			),
		)


async def test_eval_runner_rejects_conflicting_run_ids():
	import pytest

	runner = EvalRunner(FakeEngine(), "agent")
	with pytest.raises(ValueError, match="run_options.run_id conflicts with metadata.run_id"):
		await runner.run_cases(
			cases=[EvalCase(input="a", case_id="c1")],
			context=EvalRunContext(run_options={"run_id": "batch"}, metadata={"run_id": "other"}),
		)


async def test_eval_runner_rejects_invalid_context_factories_and_zero_run_id():
	import pytest

	runner = EvalRunner(FakeEngine(), "agent")
	with pytest.raises(TypeError, match="case_run_options must return a dict"):
		await runner.run_cases(
			cases=[EvalCase(input="a", case_id="c1")],
			context=EvalRunContext(case_run_options=lambda case, index: "bad"),
		)
	with pytest.raises(TypeError, match="metadata must be a dict"):
		await runner.run_cases(cases=[EvalCase(input="a", case_id="c1")], context=EvalRunContext(metadata="bad"))

	await runner.run_cases(
		cases=[EvalCase(input="a", case_id="c1")],
		context=EvalRunContext(run_options={"run_id": 0}, metadata={"run_id": 0}),
	)
	call = runner._engine.agent.calls[-1]
	assert call["options"].run_id == "0:c1"
	assert call["options"].run_id == "0:c1"


async def test_eval_store_replaces_results_by_case_id():
	store = InMemoryEvalStore()
	await store.save_result("run", EvalResult(case_id="c1", input="a", actual_output="old"))
	await store.save_result("run", EvalResult(case_id="c1", input="a", actual_output="new"))
	results = await store.list_results("run")
	assert len(results) == 1
	assert results[0].actual_output == "new"


async def test_annotation_matcher_exact_and_lexical_match():
	store = InMemoryAnnotationStore()
	await store.save_reply(
		AnnotationReply(
			case_id="a1",
			answer="cached answer",
			metadata={"input": "how do I reset my password"},
		)
	)
	matcher = AnnotationMatcher(store, threshold=0.6)

	exact = await matcher.match("how do I reset my password")
	assert exact is not None
	assert exact.method == "exact"
	assert exact.reply.answer == "cached answer"

	lexical = await matcher.match("how can I reset my password")
	assert lexical is not None
	assert lexical.method == "lexical"


async def test_annotation_matcher_uses_embedding_provider():
	class Embeddings:
		async def embed(self, texts):
			assert texts == ["billing question", "invoice payment issue"]
			return [[1.0, 0.0], [0.95, 0.05]]

		async def close(self):
			pass

	store = InMemoryAnnotationStore()
	await store.save_reply(
		AnnotationReply(
			case_id="a1",
			answer="billing answer",
			metadata={"input": "invoice payment issue"},
		)
	)
	matcher = AnnotationMatcher(store, embedding_provider=Embeddings(), threshold=0.9)

	match = await matcher.match("billing question")
	assert match is not None
	assert match.method == "vector"
	assert match.reply.answer == "billing answer"


async def test_annotation_matcher_empty_candidates_vector_failures_and_helpers():
	from axc_agent_engine.sidecar.eval.matcher import _cosine, _lexical_score, _normalize, _reply_match_text

	store = InMemoryAnnotationStore()
	matcher = AnnotationMatcher(store)
	assert await matcher.match_all("   ") == []
	assert await matcher.match_all("x") == []
	assert _normalize("  A   B ") == "a b"
	assert _lexical_score("", "x") == 0.0
	assert _cosine([], [1.0]) == 0.0
	assert _cosine([0.0], [1.0]) == 0.0
	assert _cosine([1.0], [1.0, 2.0]) == 0.0
	assert _reply_match_text(AnnotationReply(case_id="c", answer="a", metadata={"query": "q"})) == "q"

	await store.save_reply(AnnotationReply(case_id="c1", answer="a", metadata={"input": "alpha"}))

	class BrokenEmbeddings:
		async def embed(self, texts):
			raise RuntimeError("down")

	with pytest.raises(RuntimeError):
		await AnnotationMatcher(store, embedding_provider=BrokenEmbeddings(), threshold=1.1).match_all("beta")

	class ShortEmbeddings:
		async def embed(self, texts):
			return [[1.0]]

	with pytest.raises(ValueError, match="one vector"):
		await AnnotationMatcher(store, embedding_provider=ShortEmbeddings(), threshold=1.1).match_all("beta")


async def test_eval_runner_missing_agent_and_stored_suite_errors():
	import pytest

	runner = EvalRunner(FakeEngine(), "missing")
	with pytest.raises(ValueError, match="未找到"):
		await runner.run_cases([EvalCase(input="x")])

	runner = EvalRunner(FakeEngine(), "agent")
	with pytest.raises(ValueError, match="EvalStore"):
		await runner.run_suite("suite")


async def test_eval_case_executor_records_tools_usage_and_errors():
	class Agent:
		async def stream_run(self, message, *, options=None):
			yield Event.tool_call("search", "1", {})
			yield Event.cost_update(4, 5)
			yield Event.error("bad")
			yield Event.done("done")

	result = await EvalCaseExecutor().run(Agent(), EvalCase(input="q"), "c1")
	assert result.actual_tools == ["search"]
	assert result.input_tokens == 4
	assert result.output_tokens == 5
	assert result.error == "bad"
	assert result.actual_output == "done"

	class RaisingAgent:
		async def stream_run(self, message, *, options=None):
			raise ExecutionError("boom")
			yield

	result = await EvalCaseExecutor().run(RaisingAgent(), EvalCase(input="q"), "c2")
	assert result.error == "boom"


async def test_eval_scorer_custom_llm_and_auto_paths():
	scorer = EvalScorer()
	result = EvalResult(case_id="c", input="q", actual_output="a", actual_tools=["read"])
	await scorer.score(EvalCase(input="q"), result, custom_judge=lambda c, r: 0.7)
	assert result.score == 0.7

	class Judge:
		async def judge(self, case, result):
			return 0.8, "ok"

	await scorer.score(EvalCase(input="q", expected_output="a"), result, judge=Judge())
	assert result.score == 0.8
	assert result.judge_reason == "ok"
	assert scorer.auto_score(EvalCase(input="q", expected_output="a", expected_tools=["read"]), result) == 1.0


async def test_llm_judge_parse_and_error_paths():
	class LLM:
		def __init__(self, response="", fail=False):
			self.response = response
			self.fail = fail

		async def ask(self, prompt):
			if self.fail:
				raise RuntimeError("down")
			return self.response

	score, reason = await LLMJudge(LLM("0.8|great")).judge(
		EvalCase(input="i", expected_output="e"), EvalResult("c", "i", "a")
	)
	assert (score, reason) == (0.8, "great")
	for invalid in ("1.5|great", "0.4 maybe", "unclear", "NaN|unclear"):
		with pytest.raises(ValueError):
			await LLMJudge(LLM(invalid)).judge(EvalCase(input="i"), EvalResult("c", "i", "a"))
	with pytest.raises(RuntimeError, match="down"):
		await LLMJudge(LLM(fail=True)).judge(EvalCase(input="i"), EvalResult("c", "i", "a"))


def test_generate_report_summary_and_empty():
	empty = generate_report([])
	assert empty.total_cases == 0
	report = generate_report(
		[
			EvalResult("c1", "i", "a", score=1.0, input_tokens=1, output_tokens=2, duration_ms=3),
			EvalResult("c2", "i", "b", score=0.2, input_tokens=4, output_tokens=5, duration_ms=6),
		],
		pass_threshold=0.6,
	)
	assert report.passed == 1
	assert report.failed == 1
	assert report.avg_score == 0.6
	assert "评估报告: 2 用例" in report.summary()
