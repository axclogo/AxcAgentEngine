# Failure analysis / 失败分析

Host import / 宿主唯一导入路径：`axc_agent_engine.sidecar.failure_miner`。

公开导出 / Exports: `FailureCluster`, `FailureMiningReport`, `FailureRecord`, `FailureReportBuilder`, `infer_failure_category`, `suggest_action`.

`core.py` owns the application data models and algorithms; `__init__.py` is the public export boundary. / `core.py` 归属应用数据与算法，`__init__.py` 是公开导出边界。

`FailureReportBuilder.build(records, min_count=1)` returns grouped `FailureMiningReport` findings from `FailureRecord` inputs. `infer_failure_category(message)` and `suggest_action(category, tool_name="")` return strings. They do not retry tasks or modify systems. Ordinary Python argument/data errors propagate; there are no external resources or cleanup obligations.

归类和建议只计算数据，不执行修复、不改变任务终态。

[Sidecar boundary / 边界](../README.md) · [SDK](../../../docs/SDK.md)
