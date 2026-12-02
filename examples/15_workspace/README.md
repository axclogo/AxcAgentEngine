# 隔离工作区和补丁证据

[示例学习顺序](../README.md) · [方法契约](../../docs/SDK.md)

## 本例新增了什么

在临时 Git worktree 中执行 file_write；独立验收器读取导出的不可变补丁，源 checkout 不变，显式释放工作树。

## 运行

从仓库根目录执行 `python -m examples.15_workspace.run`。
模型资源由调用者创建并拥有；传入 `main(models=AgentModels(...))` 时，示例只关闭 Host，不关闭调用者模型。未传 models 时从环境创建模型，结束时显式关闭。示例11的 run_case 同样借用模型；示例09自带受控模型。

## 验证

`python -m pytest tests/docs -q --no-cov` 实际运行本示例及相关分支。受控模型只决定文本和工具请求，Host、插件、会话、任务、存储与清理使用真实实现；测试核对返回值、终态和可观察记录。此验证不代表真实模型推理质量或生产业务验收。
