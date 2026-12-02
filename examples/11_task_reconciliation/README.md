# 未知写入效果核对

[示例学习顺序](../README.md) · [方法契约](../../docs/SDK.md)

## 本例新增了什么

向临时 SQLite 账本写入后注入断连；原错误保留，宿主启动 recover_tasks，让独立只读运行核对外部证据。不得重复写入。

## 运行

从仓库根目录执行 `python -m examples.11_task_reconciliation.run`。
`run_case(model, directory, outcome)` 接收调用者拥有的模型；outcome 为 applied / not_applied / partial，目录必须是新的临时目录。ConnectionError 原样记录；效果未知时不得直接重放写入。返回 correct_reconciliation 只说明核对结论与账本一致，不表示业务验收 accepted。

模型资源由调用者创建并拥有；传入 `main(models=AgentModels(...))` 时，示例只关闭 Host，不关闭调用者模型。未传 models 时从环境创建模型，结束时显式关闭。示例11的 run_case 同样借用模型；示例09自带受控模型。

## 验证

`python -m pytest tests/docs -q --no-cov` 实际运行本示例及相关分支。受控模型只决定文本和工具请求，Host、插件、会话、任务、存储与清理使用真实实现；测试核对返回值、终态和可观察记录。此验证不代表真实模型推理质量或生产业务验收。
