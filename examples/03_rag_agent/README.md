# 检索已有资料

[示例学习顺序](../README.md) · [方法契约](../../docs/SDK.md)

本例默认使用 `WenSuo-BGE` 检索本目录 docs，并通过 `knowledge_read` 核对带版本的原文。

安装 `python -m pip install -e '.[knowledge]'`，按文索说明用 `ws models download` 准备 BGE 模型，然后从项目根目录运行 `python -m examples.03_rag_agent.run`。依赖为 PyPI 正式文索 >=0.3.0,<0.4，不需要本地源码。

[run.py](run.py) 将宿主持有的 `WenSuoKnowledgeIndex` 挂载到 `knowledge.index`。[wensuo.yaml](wensuo.yaml) 启用 BGE，并仅索引 docs。查询前严格同步文件变化，索引与缓存持久化，后续运行复用。模型路径和解析配置放文索配置，不放 Agent YAML。

`main(models=..., root=..., index=...)` 可指定知识目录或已构造的索引。传入 `ExternalEmbeddingKnowledgeIndex(embedding_client)` 并先写入文档即可使用自己的向量模型；示例按索引的 mode 选择配置。传入资源都由调用者关闭；默认创建的资源按 Host、索引、模型顺序关闭。外部模型客户端须实现异步 embed(texts)，返回等量等维的向量。

搜索引用提供 document_id、doc_sha256；阅读沿用这两个字段及 next_offset。文档版本变化直接报错，应重新搜索。未实现阅读的外部索引只提供搜索工具。完整配置、失败和所有权契约见[知识库插件](../../axc_agent_engine/plugins/general/context/knowledge/README.zh-CN.md)。

验证：`AXC_WENSUO_MODELS_DIR="$HOME/.cache/wensuo/models" python -m pytest tests/acceptance/test_wensuo_knowledge.py tests/acceptance/test_knowledge_reading.py tests/acceptance/test_wensuo_dense.py -q`。缺少依赖或模型的跳过不代表验收。测试使用真实检索模型和存储，生成模型仅提供受控工具请求，不代表真实问答质量。`python -m pytest tests/docs -q` 覆盖外部索引的示例入口。
