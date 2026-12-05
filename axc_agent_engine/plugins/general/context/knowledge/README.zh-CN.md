# knowledge 知识库

[English](README.md)

## 用途与两种模式

知识库只通过宿主持有的 `knowledge.index` 使用一个明确选择的检索后端。

| `mode` | 后端 | 模型选择 |
| --- | --- | --- |
| `WenSuo-BGE`（默认） | `WenSuoKnowledgeIndex`：目录持久化索引、词法与 BGE 融合、引用及版本绑定阅读 | 使用文索内置 BGE，必须启用 `dense.enabled` |
| `External-Embedding` | `ExternalEmbeddingKnowledgeIndex`：内存 BM25 与向量融合、元数据过滤、可选宿主回调 | 宿主注入自己选择的异步 `EmbeddingClient`，可以是本地或远程模型 |

外部模式实际用所选模型生成文档向量和查询向量，不会把外部模型塞进文索内部 BGE 引擎。插件不创建网络客户端，不管理凭据。模式必须与索引的 `mode` 一致；资源缺失、模式不符、未知配置和废弃挂载均直接报错，不存在隐式纯词法或哈希伪向量降级。

## 注册与配置

```python
from axc_agent_engine.host import KnowledgePlugin, PluginRegistry

registry = PluginRegistry()
registry.register_plugin(KnowledgePlugin)
```

```yaml
plugins:
  knowledge:
    enabled: true
    mode: WenSuo-BGE
    candidate_k: 30
    include_trace: false
```

| 配置 | 默认值 | 含义 |
| --- | --- | --- |
| `mode` | `WenSuo-BGE` | 上述两种模式之一 |
| `namespace` | `""` | 默认检索范围 |
| `filters` | `{}` | 默认来源及元数据过滤，受后端支持范围约束 |
| `candidate_k` | `30` | 正整数候选数量 |
| `include_trace` | `false` | 返回检索追踪并显示分数 |

[manifest.json](manifest.json) 不依赖其他插件或运行时服务。宿主另行注册执行策略。`knowledge_search` 与可选的 `knowledge_read` 均使用 `knowledge_read` 能力。只挂载 `knowledge.index`；导入、向量客户端与可选回调在构造索引时配置。插件不会自动向上下文塞入检索内容。

## 接入外部向量模型

专属公开类型从 `axc_agent_engine.plugins.general.context.knowledge.host` 导入；`_support` 属于私有实现。

```python
from axc_agent_engine.plugins.general.context.knowledge.host import (
	ExternalEmbeddingKnowledgeIndex,
	LocalFileIngestionPipeline,
)

# embedding_client implements async embed(texts). 宿主模型适配器实现异步 embed(texts)。
index = ExternalEmbeddingKnowledgeIndex(embedding_client)
ingested = LocalFileIngestionPipeline(workspace="/data/docs").ingest(["."])
if ingested.errors:
	raise RuntimeError("; ".join(ingested.errors))
await index.add_documents(ingested.documents)
agent = await template.instantiate(
	models=models,
	mounts={"knowledge.index": index},
	overrides={"plugins.knowledge.mode": "External-Embedding"},
)
```

宿主负责模型、密钥、适配器及持久化。`EmbeddingClient.embed(texts)` 按输入顺序返回等量、非空、等维且数值有限的向量。文档和查询必须使用同一模型及维数；切换模型要重新生成文档向量，也可显式提供预计算向量。参考实现是内存索引、线性向量检索，不是持久化向量数据库。需要自有存储时，宿主实现 `KnowledgeIndex`：声明 `mode="External-Embedding"`，实现异步 `search_with_trace(request) -> KnowledgeSearchResponse`。不接受字典返回值或方法名兼容路径。

`ExternalEmbeddingKnowledgeIndex(embedding_client, reranker=None, query_rewriter=None)` 借用全部回调。可选 `QueryRewriter.rewrite(query, max_queries=4)` 返回字符串列表，检索保留原查询；可选 `Reranker.rerank(query, results, top_k)` 返回最终结果列表，主动返回空列表会得到空结果。回调报错及错误返回类型直接传播。BM25、向量召回都先过滤后限量，再进行倒数排名融合；`min_score` 在可选重排前过滤融合分数，不代表语义概率。来源、命名空间和 ACL 标签只控制检索范围，不代替授权。

| 索引方法 | 契约 |
| --- | --- |
| `set_documents(documents, embeddings)` | 使用对齐向量替换完整索引；数量不符抛 `InvalidArgumentError` |
| `set_document_embedding(doc_id, embedding)` | 替换已有文档向量；未知 ID 抛 `KeyError` |
| `await add_documents(documents, embeddings=None)` / `upsert_documents(...)` | 未提供向量时调用模型；模型返回数量不符抛 `ProviderContractError` |
| `await delete_documents(ids)` / `delete_by_filter(filters)` | 返回删除数量，重建 BM25 |
| `await list_documents()` | 返回包含原 `KnowledgeDocument` 对象的新列表 |
| `await bm25_search(query, top_k=30, filters=None)` / `vector_search(...)` | 返回 `list[RetrievalResult]`；向量检索除空索引外实际调用所选模型 |
| `await search(request, top_k=5, candidate_k=30)` / `search_with_trace(...)` | 返回命中列表 / 类型化响应；请求对象字段优先于独立数量参数 |

向量维度不符或非有限数值抛 `ProviderContractError`。替换与更新在完整构建后才发布，失败保留原文档、向量和 BM25。Host 关闭不关闭挂载索引或借用模型；空对象、空缓存仍是有效资源。

## 导入与数据契约

`LocalFileIngestionPipeline(chunker=None, parsers=None, workspace="", namespace="", default_metadata=None)` 在参数省略时使用 `SemanticChunker` 和文本/PDF 解析器；显式空解析器列表保持为空。`ingest(sources)` 返回 `IngestionResult(documents, sources, errors)`，不写索引。宿主必须先检查错误再发布。文件缺失、越出工作区、显式文件无解析器以及解析器的 `OSError`/`ValueError`/`RuntimeError` 会按来源记录；目录遍历失败也按来源记录；目录扫描只选择支持的扩展名，空文本不生成文档；其他异常直接传播。

`DocumentParser` 实现 `supports(path)` 和 `parse(path) -> SourceDocument | None`。`TextDocumentParser` 读取 UTF-8 和元数据；`PdfDocumentParser` 依赖 PyMuPDF，读取页文本并始终关闭 PDF。缺少 PyMuPDF 抛由 `ImportError` 引起的 `RuntimeError`。`SemanticChunker(max_chunk_size=2000, chunk_overlap=200)` 将参数转整数并限制最小值为 128/0；`chunk_document(content, source="", title="")` 保留标题上下文，返回 `list[Chunk]`。这些组件均不创建向量模型。

| 公开数据类型 | 字段 / 行为 |
| --- | --- |
| `Chunk` | content、content_with_context、source、heading_path、chunk_index、content_hash、metadata；`to_dict()` |
| `SourceDocument` / `IngestionResult` | id/text/source/metadata；documents/sources/errors |
| `KnowledgeDocument` | id、text、source、metadata |
| `KnowledgeFilter` | namespace、metadata、source、source_prefix、allowed_acl_tags；`matches(document)`；错误 ACL 列表抛 `TypeError` |
| `KnowledgeSearchRequest` | query、top_k=5、candidate_k=30、filters=None、min_score=None、include_trace=False |
| `RetrievalResult` | id/text/score/retrieval、source/metadata/citation/highlights；`to_dict()` 显示分数保留四位小数 |
| `RetrievalTrace` | query、rewritten_queries、candidate_count、returned_count、filtered、reranked；`to_dict()` |
| `KnowledgeSearchResponse` | results、trace=None、ranked=False、metadata={}；`to_dict()` |
| `KnowledgeIndex` | `mode` 与异步 `search_with_trace(request)`；两种官方索引均满足该契约 |

`ranked=True` 保留后端顺序和阈值语义；未排序响应按分数排序、过滤。工具返回 `mode`、`results`、可选 `trace`，以及放入 `sources` 的响应元数据。插件不再拼接多个索引的结果；后端异常直接传播。

## 文索持久化目录后端

安装可选依赖 `axc-agent-engine[knowledge]`，要求 `axc-wensuo>=0.3.0,<0.4`。[文索 0.3.0](https://pypi.org/project/axc-wensuo/0.3.0/) 已在 PyPI 发布，无需本地文索源码；开发本项目时在仓库根目录执行 `python -m pip install -e '.[knowledge]'`。普通宿主/插件导入不加载文索或 ONNX；只有选用该资源才需要依赖。PDF/Office 解析依赖及模型资产由宿主按文索说明准备。

```python
from axc_wensuo import KnowledgeBase
from axc_agent_engine.plugins.general.context.knowledge.host import WenSuoKnowledgeIndex

async with WenSuoKnowledgeIndex(lambda: KnowledgeBase("/data/authorized-docs")) as index:
	try:
		agent = await template.instantiate(models=models, mounts={"knowledge.index": index})
		answer = await agent.run("检索部署流程，并引用原文位置。")
	finally:
		await host.close()
```

这里的 host、template、models 已由宿主装配；模板启用 knowledge 和执行策略，并授权 `knowledge_read`。完整可运行示例见 [run.py](../../../../../examples/03_rag_agent/run.py)。工厂必须在调用时创建新的 `KnowledgeBase`，不能返回其他线程已创建的实例；工厂返回资源的关闭责任交给此适配器，宿主负责关闭适配器。

| 接口 | 返回与失败 | 副作用与生命周期 |
| --- | --- | --- |
| `WenSuoKnowledgeIndex(factory, *, max_pending=8)` | 不可调用工厂抛 TypeError；非正整数容量抛 ValueError；须在运行中的事件循环构造 | 建立单线程执行器，首次操作才在该线程调用工厂；容量包括正在运行和已提交排队的查询 |
| `await search_with_trace(request, top_k=5, candidate_k=30)` | `KnowledgeSearchResponse`；request 可为请求对象或字符串；请求对象的字段优先；文索和工厂异常直接传播 | 严格同步、检索、组装均在创建文索实例的线程执行；可能更新派生索引和解析/向量缓存，不写 gaps |
| `await search(request, top_k=5, candidate_k=30)` | `list[RetrievalResult]`，与上述查询相同；空命中返回 [] | 完整状态请使用 search_with_trace |
| `await aclose()` / 异步上下文退出 | 完成关闭；后台查询及关闭失败以异常组报告 | 拒绝新查询，等已提交工作完成，再同线程关闭资源和回收执行器；取消关闭等待者不取消清理；资源关闭失败保留线程供 aclose 重试 |
| 异步上下文进入 / 后续操作 | 跨事件循环或已关闭使用抛 RuntimeError | Host/Agent 关闭不关闭宿主挂载的 index；先关闭 Host，再关闭 index |

等待容量时取消不会提交查询；提交后取消只停止等待，后台同步/查询可能继续并写入派生索引。宿主须在事件循环退出前 await aclose；关闭会报告取消后发生的后台错误，不宣称线程计算已被强制中止。此资源以文件为事实来源，提供查询与阅读，实现 `KnowledgeIndex` 而不提供文档 CRUD。搜索与阅读共享容量、取消处理和关闭队列。同步和重建管理使用文索公开 SDK。

每次查询固定 `strict=True`、`record_gaps=False`、`missing_scope="filtered"`。解析失败或锁冲突直接失败，不以部分结果或旧索引成功返回。严格查询持写锁覆盖同步和检索；本适配器串行处理同一实例的查询，其他写入者的锁冲突仍会报错。`knowledge_search` 的只读声明指不修改源文档；派生索引及缓存仍可能变化。

过滤映射：`namespace` → 文索 scope，`source` → 精确 doc_id，`source_prefix` → 路径前缀；来源均为知识库根目录内的相对路径。非空任意 metadata 和 allowed_acl_tags 无等价契约，抛 ValueError，不能静默忽略或映射成普通标签。宿主应把工厂绑定到已授权的资料根目录；模型传入的过滤不是授权。需要更复杂访问控制时由宿主提供符合契约的检索资源。

candidate_k 映射为请求候选数量；include_trace 启用诊断。min_score 省略时沿用文索重排阈值；显式零仍是概率阈值，未启用重排时会报错。融合分数不是概率。文索模型与排序仅由文索配置管理。

文索响应设置 `ranked=True`，插件保持后端顺序与阈值，命中元数据保留 backend_rank 和 backend_score；不拼接多来源。

响应 metadata 保存 backend、stale、sync_status、score_kind、missing_identifiers、query、schema_version 和可选 diagnostics，即使 results 为空也保留。工具结果的 sources 数组承载这些后端元数据，trace 则保持可选。模型可见文本包含同步状态、缺失标识符、分数类型及每项 citation；citation 保留文档/分块 ID、标题路径、位置和 doc_sha256。truncated 会明确提示，位置指向完整原文范围。后续按下节的版本绑定阅读接口核对原文。模型侧突出文档标题并精简同步状态，完整诊断保留在结构化 sources 中；仅在 include_trace 启用时展示命中分数。

## 真实向量检索评测

源码仓库提供 `tests/benchmarks/knowledge_retrieval.py` 与固定问题集 `knowledge_queries.json`。安装 knowledge extra、pytest、pytest-asyncio 后，从仓库根目录运行：

```bash
python -m tests.benchmarks.knowledge_retrieval --out /tmp/knowledge-bge-run --threads 2 --rounds 3
AXC_WENSUO_MODELS_DIR="$HOME/.cache/wensuo/models" python -m pytest tests/acceptance/test_wensuo_dense.py tests/benchmarks/test_knowledge_metrics.py -q
```

输出目录必须不存在。模型须提前由宿主准备（可使用文索 `ws models download`），默认读取 `~/.cache/wensuo/models/bge-small-zh-v1.5`；自定义目录使用 `--models-dir`。脚本核对模型文件官方哈希，使用真实 ONNX CPU 推理，不下载模型或用哈希向量替代。

评测复制当前 docs 与插件中文说明并保存哈希。固定问题涵盖标识符、口语改写、英文及无答案项；独立进程顺序运行外部 BGE、WenSuo-BGE 融合及纯向量诊断。统一 top_k=5、candidate_k=30，不启用改写和重排，固定查询随机顺序。各后端分块不同，因此比较的是接入路径，不是相同分块下的算法消融。

results.json 保存逐题原始片段、来源、名次和耗时。指标包含单片段证据 Hit@1/5、MRR@5、相关文档 Hit@5、固定 2000 字符正文预算内证据命中率、返回正文长度及无答案项返回率。证据标注按同一片段内预先指定的词组判断，是可复核的检索代理指标，不代表生成答案正确率；同主题的问题改写也不是独立业务样本。固定字符预算用于检查不同分块长度的影响，不等于相同 token 数。

性能记录进程首次建索引和查询、预热后 P50/P95、进程峰值 RSS、文索索引大小，以及增改删、阅读和关闭重开的实际耗时。查询时间包含文索严格同步，首次时间不包含模型下载；RSS 包含模型加载和索引过程，不是稳定驻留内存。结果依赖文档快照、机器和模型配置，不能外推为生产 SLA。应根据自己的资料比较两种模式的效果与成本。

真实模型宿主验收通过公开 Host/Agent 完成检索、原文校验、关闭和重开，并核对确实存在向量候选。未设置模型目录时该用例显式跳过，跳过不代表验收通过；其中生成模型使用确定性工具请求，不验证 LLM 回答质量。

## 原文阅读与分页

`knowledge.index` 可选提供异步方法 `read_document(document_id, *, expected_sha256, section=None, offset=0, max_chars=20000)`。文索适配器实现此方法；其他宿主索引可以按相同契约实现，但不要求现有检索后端增加阅读能力。插件只在方法存在时注册 `knowledge_read` 工具，沿用已有 `knowledge_read` 能力授权，无需新增资源挂载。方法存在但不可调用时初始化失败。

| 参数/结果 | 契约 |
| --- | --- |
| document_id / expected_sha256 | 必填非空字符串，分别复制搜索 citation 的 document_id / doc_sha256；版本变化必须报错 |
| section | 默认 None，读取全文；指定时使用 `父标题 > 子标题`，必须为非空字符串 |
| offset / max_chars | 所选全文或章节内的字符偏移，默认 0；每页默认及上限 20000 字符，最少 1；只接受整数，不接受布尔值 |
| 返回字典 | document_id、title、namespace、doc_sha256、section、text、offset、next_offset；next_offset 为 None 表示读完，否则沿用文档、版本和章节继续读取 |
| 返回 None | 已索引文档、原文件或章节不存在；工具明确返回错误并提示重新检索，不当作成功的空正文 |
| 异常 | 文索适配器非法参数抛 ValueError，跨事件循环或关闭后调用抛 RuntimeError；版本变化、解析、工厂及 SDK 错误直接传播，不替换成新版本内容 |

搜索结果仅为来自可阅读后端且含文档 ID/哈希的命中添加 `metadata.readable=true` 和续读提示；混合来源中的其他结果不宣称可读。示例（index 已按上节创建）：

```python
hit = (await index.search("部署步骤"))[0]
citation = hit.citation
page = await index.read_document(
	citation["document_id"],
	expected_sha256=citation["doc_sha256"],
	max_chars=2000,
)
if page is not None and page["next_offset"] is not None:
	page = await index.read_document(
		citation["document_id"],
		expected_sha256=citation["doc_sha256"],
		offset=page["next_offset"],
		max_chars=2000,
	)
```

文索阅读使用已索引的文档目录，直接解析并核对当前源文件，不再次同步整个目录。新增文件需先搜索完成同步；索引在关闭重开后可直接阅读。该行为不是历史版本存储，也不承诺无解析缓存写入。搜索过滤只约束检索，阅读授权仍由宿主绑定的资源根目录或自定义阅读器负责。

文索短分块可能合并多个章节，heading_path 不保证覆盖整个命中。默认省略 section 阅读全文，只有明确要读某个章节时才指定；引用位置范围保留后端提供的完整原文位置。翻页 offset 相对全文或所选章节，不能当作原文件行号或页码。

验证入口：`tests/plugins/test_knowledge_ranking.py`、`tests/plugins/test_wensuo.py`、`tests/acceptance/test_wensuo_knowledge.py`、`tests/acceptance/test_knowledge_reading.py`。文索相关用例需要安装 knowledge extra，缺依赖的 skip 不代表验收。测试覆盖真实 SQLite、公开 Agent 装配、失败恢复、更新删除、取消、关闭和重新打开；确定性模型不验证真实推理质量。

外部索引的替换、更新及删除均发布完整索引状态；一次检索在等待模型期间固定同一份文档、向量与 BM25 视图，并发更新从下一次检索生效。更新失败保留旧索引。目录导入逐文件解析真实路径，拒绝指向工作区外的符号链接；源文件元数据读取失败进入导入错误，不伪造修改时间。分块及重叠保留原文标点、词间分隔符和字符顺序，不插入虚构换行。
