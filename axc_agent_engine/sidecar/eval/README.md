# Evaluation / 评测

Host import / 宿主唯一导入路径：`axc_agent_engine.sidecar.eval`。

公开导出 / Exports: `AnnotationMatch`, `AnnotationMatcher`, `AnnotationReply`, `AnnotationStore`, `CaseOptionsFactory`, `EmbeddingProvider`, `EvalCase`, `EvalDataset`, `EvalReport`, `EvalResult`, `EvalRunContext`, `EvalRunner`, `EvalStore`, `InMemoryAnnotationStore`, `InMemoryEvalStore`, `LLMJudge`, `generate_report`.

runner.py executes cases and scoring; judge.py calls a host judge; matcher.py matches annotations; store.py defines persistence; report.py aggregates results. / 运行、判分、标注匹配、存储和报告职责分离。

`EvalRunner(host, agent_name, store=None, annotation_store=None)` runs the public Agent API. `run_cases`, `run_dataset` and `run_suite` return lists of `EvalResult`; `run_dataset` saves cases first, and each result is saved only after scoring. Earlier records remain if a later case fails. `run_suite` without a store raises `ValueError`; a missing Agent raises `NotFoundError`. `EvalRunContext`/`CaseOptionsFactory` supply per-case options and metadata.

Known execution failures may be recorded in `EvalResult.error`; cancellation, authentication, bad request and provider-contract exceptions are propagated. A judge failure is never converted into a score: `LLMJudge.judge` propagates the original model exception; malformed, nonfinite or out-of-range scores raise `ValueError`. Valid scores are in `[0, 1]`, optionally followed by `|reason`. A custom judge exception also propagates.

`AnnotationMatcher.match` returns `AnnotationMatch | None`; `match_all` returns a list. Exact matches short-circuit. Without an embedding provider the explicit algorithm is lexical matching; with an injected `EmbeddingProvider` failures propagate and a wrong vector count raises `ValueError`, with no lexical fallback. Provider lifecycle remains host-owned.

`AnnotationStore.save_reply/get_reply/list_replies` write, optionally retrieve, or enumerate annotations. Missing `get_reply` returns `None`; in-memory save rejects empty IDs with `ValueError`, copies reply metadata, and reads refresh LRU. `EvalStore.save_case/list_cases/save_result/list_results/delete_run` persist/enumerate/delete records; the in-memory store returns lists containing the stored DTO objects. Empty suite/run IDs on save raise `ValueError`; missing lists return `[]`, deletion is idempotent, and reads refresh LRU. Positive suite/run capacities evict the least recent group; nonpositive capacities are unbounded. `generate_report(results)` returns `EvalReport`; `summary()` renders text without writes.

判分失败不会伪装成低分或成功结果；先前已经持久化的用例/结果不会撤销。所有宿主注入的模型、标注和存储保持宿主所有权。

[Sidecar boundary / 边界](../README.md) · [SDK](../../../docs/SDK.md)

Model injection uses `LLMProvider` from `axc_agent_engine.host`, especially its async `ask(prompt, **options) -> str`; no model credentials or clients are created internally. / 模型注入复用主门面的 `LLMProvider`，不在应用内部创建凭据或客户端。
