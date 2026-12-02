# Cost analysis / 成本分析

Host import / 宿主唯一导入路径：`axc_agent_engine.sidecar.cost_optimizer`。

公开导出 / Exports: `CostBreakdown`, `CostEstimator`, `CostFinding`, `CostOptimizationReport`, `CostReportBuilder`, `CostSample`, `ModelPrice`.

`core.py` owns the application data models and algorithms; `__init__.py` is the public export boundary. / `core.py` 归属应用数据与算法，`__init__.py` 是公开导出边界。

`CostEstimator.estimate(sample)` returns estimated spend using the configured model price, or the explicitly configured default (zero-priced by default). `CostReportBuilder.build(samples)` returns `CostOptimizationReport`; `findings(..., spend=CostBreakdown(...))` returns findings. `ModelPrice`, `CostSample`, `CostBreakdown`, `CostFinding` and `CostOptimizationReport` are data contracts. Invalid Python arguments/arithmetic errors propagate; these dataclasses do not promise universal input validation. No billing, model changes or external writes occur.

报告是估算，未知模型未配置价格时按默认价格计算；建议不会自动更换模型或配置。

[Sidecar boundary / 边界](../README.md) · [SDK](../../../docs/SDK.md)
