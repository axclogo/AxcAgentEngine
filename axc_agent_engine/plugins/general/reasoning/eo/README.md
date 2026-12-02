# Evaluator–Optimizer

[manifest.json](manifest.json) · [plugin.py](plugin.py)

Evaluate completed candidates and revise rejected answers. Unlike ReAct next-action selection or POR decomposition, EO focuses on candidate quality. Use it for writing, reports and deliverables with explicit criteria.

Configuration: `criteria` defaults to `Satisfy the user request.`; `max_evaluations` defaults to 3 and must be positive. Evaluation uses the host utility model, or the primary model according to the existing AgentModels contract. Separate model calls do not establish independent business acceptance. The host owns providers and credentials.

Requires `runtime.model_turn` and `runtime.auxiliary_model`; no separately enabled ReAct behavior is required. Candidate generation can use registered tools. The evaluator returns strict JSON with boolean `passed` and nonempty string `feedback`. Malformed replies and provider failures propagate; exhausted evaluation budget yields ERROR. Decisions are checkpointed before evaluation events and are not repeated on resume.

For contractual tasks, successful `submit_task_result` hands control to independent task verifiers. Model evaluation does not replace those verifiers. Cross-attempt correction uses `ExecutionPolicy.max_attempts`; the conversational evaluation limit does not change task authorization. See [task runtime](../../../../../docs/TASK_RUNTIME.md).

```yaml
name: example
runtime:
  strategy: eo
```

[Acceptance tests / 验收测试](../../../../../tests/acceptance/test_execution_modes.py)
