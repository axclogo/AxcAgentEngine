# Examples

These examples are small starting points for common host integrations.

| Example | Purpose |
| --- | --- |
| `01_basic_chat` | Minimal Agent YAML and Python SDK usage. |
| `02_tool_agent` | Built-in tools and capability gates. |
| `03_rag_agent` | Knowledge plugin with local documents. |
| `04_streaming` | Streaming events from `agent.stream()`. |
| `05_custom_plugin` | Writing and loading a custom plugin. |
| `06_multi_agent` | Sidecar multi-agent orchestration. |
| `07_simulation` | Debate/red-blue simulation sidecar examples. |
| `08_custom_loop` | Select a host-defined single-reply loop or the bundled POR strategy in the same template. |
| [09_live_input](09_live_input/run.py) | Offline POR progress, live input, cancellation and checkpoint forks. |
| [10_task_runtime](10_task_runtime/run.py) | Offline SQLite tasks, immutable artifacts and independent host verification. |
| [11_task_reconciliation](11_task_reconciliation/run.py) | Real-model write-disconnect injection and evidence-backed reconciliation against an isolated SQLite ledger. |

Examples 01–07 explicitly register POR and select its auto mode. Example 08 registers both implementations. Set `runtime.strategy` to `single_reply` or `por` and run `python examples/08_custom_loop/run.py`.

示例 01–07 显式注册并选择官方 POR 的自动路由模式。示例 08 在同一模板中启用两个循环，由 `runtime.strategy` 选择。

Inspect example 01 offline with `axc inspect --agent examples/01_basic_chat/agent.yaml`. Example 08 uses a host registry. Call `agent.inspect()` on that host to see the selected strategy and run `python -m pytest -q tests/engine/test_example_strategies.py` to check both selections offline.

Before running examples, install the package in editable mode:

```bash
pip install -e ".[dev,api]"
```

Set the LLM endpoint expected by each example in environment variables or in
the example host code. Do not commit API keys.

Run `python -m examples.09_live_input.run` to revise an active plan. Add `--cancel` to see an accepted message reported as unprocessed. Both modes run without an API key.

离线运行 `python -m examples.09_live_input.run --fork`，从原 POR 计划的历史检查点创建独立分支，并在子分支提出新指令。

Example 02 enables read-only `file_grep` through the builtin tools plugin. Install ripgrep in the command environment to use it. 示例 02 通过预置工具插件启用只读代码搜索，调用时需要命令环境提供 `rg`。

## Durable task examples

Run from the repository root with module entry points so Python uses the current checkout:

- `python -m examples.10_task_runtime.run`: offline SQLite execution through a trusted host `TaskExecutor` returning typed `TaskResult`, with independent verification. It does not exercise model tool submission or measure real-model quality.
- `python -m examples.06_multi_agent.run_group_chat`
- `python -m examples.06_multi_agent.run_supervisor`
- `python -m examples.07_simulation.run_debate`
- `python -m examples.07_simulation.run_redblue`

Discussion examples use explicit resources and a per-turn contract factory from `examples.task_host`.
Their verifier checks discussion format only; engineering acceptance requires host-defined behavior and artifact tests.

Run `python -m examples.11_task_reconciliation.run` with `AXC_LLM_BASE_URL`, `AXC_LLM_API_KEY` and
`AXC_LLM_MODEL` for a single synthetic disconnect case. `run_case(model, directory, outcome)` accepts a host
provider adapter and `applied` / `not_applied` / `partial`; use a fresh temporary directory per run.
The ledger commits before the injected connection error, and a separate read-only connection verifies the outcome.
`correct_reconciliation` measures the recorded verdict and absence of repeated writes, not business acceptance.
No host resolve, guessed references or model-output repair is used.
