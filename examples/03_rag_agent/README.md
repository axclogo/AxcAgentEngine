# 检索已有资料

[示例学习顺序](../README.md) · [方法契约](../../docs/SDK.md)

## 本例新增了什么

增加本地知识检索；只读本目录 docs 中的演示资料。

## 运行

从仓库根目录执行 `python -m examples.03_rag_agent.run`。
模型资源由调用者创建并拥有；传入 `main(models=AgentModels(...))` 时，示例只关闭 Host，不关闭调用者模型。未传 models 时从环境创建模型，结束时显式关闭。示例11的 run_case 同样借用模型；示例09自带受控模型。

## 使用文索持久化索引

在本项目根目录执行 `python -m pip install -e '.[knowledge]'`，再运行 `python -m examples.03_rag_agent.run_wensuo`。文索依赖从 PyPI 安装正式发行包（>=0.3.0,<0.4），无需本地文索源码。

[run_wensuo.py](run_wensuo.py) 将宿主创建的 `WenSuoKnowledgeIndex` 挂载到 knowledge.index，并清空原示例的 sources，避免重复检索同一资料。[wensuo.yaml](wensuo.yaml) 显式选择词法检索并仅纳入 docs，因此演示不需要下载向量模型。运行会在文索配置的索引目录生成 SQLite 与派生缓存；第二次运行复用索引，文件变更在严格查询前同步。需要向量检索时，由宿主准备模型并修改文索配置，不在 Agent YAML 中配置模型路径或资源实例。

`main(models=..., root=...)` 可指定自己的知识库目录及其文索配置。关闭顺序为 Host、文索适配器、示例自己创建的模型；传入的模型仍由调用者关闭。源码与安装包边界、过滤限制和取消语义见[知识库插件说明](../../axc_agent_engine/plugins/general/context/knowledge/README.zh-CN.md#文索持久化目录后端)。

示例要求先用 knowledge_search 找资料，再用 knowledge_read 核对原文。阅读参数 document_id、expected_sha256 来自搜索引用；按 next_offset 继续翻页，沿用原版本与章节。默认读取全文，明确需要某节时才指定 section。文档变化会报错，应重新搜索；原文阅读不重复同步整个目录。工具和宿主方法的完整契约见[原文阅读与分页](../../axc_agent_engine/plugins/general/context/knowledge/README.zh-CN.md#原文阅读与分页)。

执行 `python -m pytest tests/acceptance/test_wensuo_knowledge.py tests/acceptance/test_knowledge_reading.py -q` 验证实际装配、搜索后阅读、出处、版本变化与失败恢复、取消和持久化；缺少可选文索依赖时的跳过不代表验证通过。

## 验证

`python -m pytest tests/docs -q --no-cov` 实际运行本示例及相关分支。受控模型只决定文本和工具请求，Host、插件、会话、任务、存储与清理使用真实实现；测试核对返回值、终态和可观察记录。此验证不代表真实模型推理质量或生产业务验收。
