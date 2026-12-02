# Trace distillation / 轨迹提炼

Host import / 宿主唯一导入路径：`axc_agent_engine.sidecar.distiller`。

公开导出 / Exports: `DistillationReport`, `DistillationReportBuilder`, `DistilledRule`, `ExecutionTrace`, `TraceStep`.

`core.py` owns the application data models and algorithms; `__init__.py` is the public export boundary. / `core.py` 归属应用数据与算法，`__init__.py` 是公开导出边界。

`DistillationReportBuilder.build(traces, min_success_score=0.7)` returns `DistillationReport` from `ExecutionTrace`/`TraceStep` inputs. `DistilledRule` records inferred patterns. This is deterministic in-memory analysis, not a model call or a skill installer. Python data/argument errors propagate; caller-owned inputs are not persisted. A proposed rule does not establish its validity for production.

提炼结果是供宿主审核的建议，不写入插件配置，不自动安装 skill。

[Sidecar boundary / 边界](../README.md) · [SDK](../../../docs/SDK.md)
