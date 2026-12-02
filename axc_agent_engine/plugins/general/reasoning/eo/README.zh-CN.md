# Evaluator–Optimizer

[manifest.json](manifest.json) · [plugin.py](plugin.py)

评估候选回答并根据反馈修正，侧重结果质量。与 ReAct 的逐步行动、POR 的任务拆解不同，EO 在生成完成后进行独立模型调用评估。适合写作、报告、需要明确标准的交付迭代。

配置：`criteria` 默认 `Satisfy the user request.`；`max_evaluations` 默认 3，必须为正整数。评估使用宿主注入的 utility 模型（未单独提供时按已有 AgentModels 契约使用主模型），模型和凭据由宿主持有。不同模型调用不等同于独立业务验证。

清单要求 `runtime.model_turn` 与 `runtime.auxiliary_model`，不要求用户另外启用 ReAct。每次候选生成仍可调用已注册工具。评估返回严格 JSON：`passed` 为布尔值，`feedback` 为非空字符串；非法响应和模型错误直接失败，评估预算耗尽返回 ERROR。评估决定在事件发送前写入检查点，恢复时不重新调用已完成的评估。

任务模式下，`submit_task_result` 成功后立即交给任务运行时的独立验证器，不用模型自评分替代任务验收。跨尝试修正沿用 `ExecutionPolicy.max_attempts`，`max_evaluations` 不改变宿主授权的任务预算。详见 [任务 EO](../../../../../docs/TASK_RUNTIME.md#eo评估修正闭环)。

```yaml
name: example
runtime:
  strategy: eo
```

[Acceptance tests / 验收测试](../../../../../tests/acceptance/test_execution_modes.py)
