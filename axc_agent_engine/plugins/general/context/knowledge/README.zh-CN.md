# knowledge

[English](README.md)

## 用途

通过过滤、混合检索与可选重排查询宿主挂载的知识资源。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, KnowledgePlugin

registry = PluginRegistry()
registry.register_plugin(KnowledgePlugin)
```

```yaml
plugins:
  knowledge:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `sources` | `[]` | 本地知识源路径列表。 |
| `chunk_size` | `512` | 知识文档切块最大字符数。 |
| `chunk_overlap` | `50` | 相邻切块的重叠字符数。 |
| `namespace` | `""` | 知识库命名空间。 |
| `filters` | `{}` | 默认检索过滤器。 |
| `candidate_k` | `30` | 混合检索候选数量。 |
| `include_trace` | `false` | 检索结果是否默认包含 trace 信息。 |
| `metadata` | `{}` | 导入知识源时附加的默认 metadata。 |
| `rerank` | `{}` | 检索结果重排配置。 |
| `query_rewrite` | `{}` | 查询改写配置。 |

## 工具与依赖

声明工具：`knowledge_search`；挂载索引支持阅读时还提供 `knowledge_read`

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

须提供本地 `sources`，或通过 `await template.instantiate(models=..., mounts=...)` 挂载 `knowledge.index`、`knowledge.documents`、`knowledge.vector_store` 中的检索来源。向量存储还要求 `knowledge.embedding`；`knowledge.reranker` 可提供宿主重排序器。没有来源的空配置会报错。本地文档索引是显式选择的本地路径，不在挂载资源失败时替代它；宿主资源错误会传播。

启用查询改写或 LLM 重排后使用 `AgentModels.utility`（未单独提供时使用其明确的默认模型选择）。带空缓存的模型和检索回调仍是有效注入对象，只有 `None` 表示缺失。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须在 Agent 行为初始化前挂载模型服务提供者；清单不选择模型或提供者。

## 宿主导入与查询接口

知识专属能力从 `axc_agent_engine.plugins.general.context.knowledge.host` 导入；注册类 `KnowledgePlugin` 仍从主门面 `axc_agent_engine.host` 导入。`_support` 属于实现，不是宿主导入路径。

| 宿主能力 | 公开类型 |
| --- | --- |
| 本地导入 | `LocalFileIngestionPipeline`、`SemanticChunker`、`Chunk`、`SourceDocument`、`IngestionResult`、`DocumentParser`、`TextDocumentParser`、`PdfDocumentParser` |
| 索引与查询 | `InMemoryKnowledgeIndexStore`、`KnowledgeIndexStore`、`KnowledgeDocument`、`KnowledgeFilter`、`KnowledgeSearchRequest`、`KnowledgeSearchResponse`、`RetrievalResult`、`RetrievalTrace` |
| 注入检索资源 | `EmbeddingClient`、`HashEmbeddingClient`、`Reranker`、`QueryRewriter` |
| 文索目录知识库 | `WenSuoKnowledgeIndex` |

`knowledge.vector_store` 使用共享的 `VectorStore` 与 `VectorSearchMatch`，从主门面 `axc_agent_engine.host` 导入。

```python
from axc_agent_engine.plugins.general.context.knowledge.host import (
	HashEmbeddingClient,
	InMemoryKnowledgeIndexStore,
	KnowledgeSearchRequest,
	LocalFileIngestionPipeline,
	SemanticChunker,
)

pipeline = LocalFileIngestionPipeline(chunker=SemanticChunker(), workspace="./knowledge")
result = pipeline.ingest(["guide.md"])
if result.errors:
	raise RuntimeError("; ".join(result.errors))
index = InMemoryKnowledgeIndexStore(embedding_client=HashEmbeddingClient())
await index.add_documents(result.documents)
response = await index.search_with_trace(KnowledgeSearchRequest("installation", include_trace=True))
agent = await template.instantiate(models=models, mounts={"knowledge.index": index})
```

`ingest` 返回文档、成功读取的路径及逐源错误；空文件被忽略。显式指定的文件没有匹配解析器时记录错误；扫描目录时按支持的后缀筛选文件。可选 PDF 解析器需要单独安装 `PyMuPDF`，缺失时明确抛安装错误，导入流水线将其记录在 errors 中；Agent 初始化遇到任何源错误都会拒绝继续。`SemanticChunker.chunk_document` 保留标题上下文。`HashEmbeddingClient` 是本地确定性哈希，不是语义模型，也不在其他资源失败时自动替代它们。

内存索引提供 `add_documents` / `upsert_documents`、`delete_documents` / `delete_by_filter`、`list_documents`、`bm25_search`、`vector_search`、`search` 和 `search_with_trace`。无匹配时返回空结果；嵌入、重排和查询改写资源的错误原样传播。挂载资源及其外部客户端归宿主所有，Host 关闭不接管它们。直接管理索引不需要 Agent 或模型；LLM 检索策略仍属插件内部行为，不另设宿主入口。

### 方法契约

这些是本地基础能力。宿主负责选择资料、授权过滤条件、存储和外部客户端；插件负责检索行为。数据类保存有类型的数据，不额外套一层通用运行校验；协议描述宿主实现，其异常按调用链传播。

| 构造或方法 | 返回与失败 | 副作用 |
| --- | --- | --- |
| `SemanticChunker(max_chunk_size=2000, chunk_overlap=200)` | 分块器；参数先 `int` 转换，再将大小限制为至少 128、重叠至少 0；非法转换异常传播 | 保存分块配置 |
| `chunk_document(content, source="", title="")` | `list[Chunk]`，空白文本返回空列表 | 计算分块与哈希，无 IO |
| `TextDocumentParser()` / `PdfDocumentParser()` | 解析器实例，不打开文件 | 无 |
| 两种解析器及 `DocumentParser` 的 `supports(path)` | `bool`；内置实现根据后缀判断 | 不读文件 |
| `TextDocumentParser.parse(path)` | `SourceDocument`；文件和 UTF-8 异常传播 | 读取文本与文件元数据 |
| `PdfDocumentParser.parse(path)` | `SourceDocument`；缺 PyMuPDF 抛 `RuntimeError` 并保留 `ImportError` cause；文件或解析异常传播 | 读取页面，始终关闭已打开的 PDF |
| `DocumentParser.parse(path)` | 宿主协议返回 `SourceDocument`；没有文档时可返回 `None` | 宿主实现决定读取方式 |
| `LocalFileIngestionPipeline(chunker=None, parsers=None, workspace="", namespace="", default_metadata=None)` | 导入器；只有 None 使用内置分块器/解析器，显式空解析器列表保持为空 | 借用分块器/解析器，复制默认 metadata |
| `ingest(sources)` | `IngestionResult`；缺失或越界源、显式文件无解析器及解析器的 `OSError` / `ValueError` / `RuntimeError` 进入 `errors`；其他异常传播 | 遍历、读取和计算哈希，不写索引 |
| `HashEmbeddingClient(dimensions=256)` / `await embed(texts)` | 客户端 / `list[list[float]]`；最小维度 8，宿主须传整数维度和字符串文本 | 仅本地确定性计算 |
| `EmbeddingClient.embed(texts)` | 宿主异步协议，返回向量列表 | 可调用宿主的外部嵌入服务 |
| `Reranker.rerank(query, results, top_k)` | 宿主异步协议，返回 `list[RetrievalResult]` | 宿主决定排序方式 |
| `QueryRewriter.rewrite(query, max_queries=4)` | 宿主异步协议，返回 `list[str]` | 宿主决定查询生成方式 |

`InMemoryKnowledgeIndexStore(embedding_client=None, reranker=None, query_rewriter=None)` 无 IO 地构造空内存索引，实现 `KnowledgeIndexStore`，借用注入的回调。下列索引操作中已在协议声明的方法同样适用于宿主实现。

| 方法 | 返回与失败 | 副作用 |
| --- | --- | --- |
| `set_documents(documents, embeddings=None)` | `None`；向量数量不匹配抛 `InvalidArgumentError` | 替换全部文档/向量并重建 BM25，构建成功后才发布，不调用嵌入服务 |
| `set_document_embedding(doc_id, embedding)` | `None`；ID 不存在则不改变状态 | 替换已有文档的向量 |
| `await add_documents(documents, embeddings=None)` / `upsert_documents(...)` | `None`；宿主向量数量不匹配抛 `InvalidArgumentError`，嵌入返回数量错误抛 `ProviderContractError`，回调异常原样传播 | 完成新文档/向量/BM25 构建后才发布，失败保留原索引 |
| `await delete_documents(ids)` / `delete_by_filter(filters)` | 删除数量；非法过滤条件抛 `TypeError` | 删除文档/向量并重建 BM25 |
| `await list_documents()` | `list[KnowledgeDocument]` | 新列表包含已存储文档对象，不深复制 |
| `await bm25_search(query, top_k=30, filters=None)` | `list[RetrievalResult]`；非法过滤条件/标签抛 `TypeError` | 本地排序，不修改文档 |
| `await vector_search(query, top_k=30, filters=None)` | `list[RetrievalResult]`；空索引返回 []，非空索引缺嵌入客户端抛 `MissingServiceError`，返回数量错误抛 `ProviderContractError`，回调异常原样传播 | 调用显式注入的嵌入客户端，不以哈希替代、不修改文档 |
| `await search(request, top_k=5, candidate_k=30)` / `search_with_trace(...)` | 结果列表 / `KnowledgeSearchResponse`；回调、过滤及向量检索异常传播 | 可能调用嵌入、改写和重排，不写文档 |

需要过滤、最低分或追踪时传入 `KnowledgeSearchRequest`，其字段优先于单独传入的 top_k/candidate_k。宿主传入的文档和向量列表必须对应；数量不符或嵌入响应数量错误都在发布前拒绝，不扩展成维度/数值 schema 校验。替换和更新完成整套新索引构建后才发布，失败时文档、向量和 BM25 保持上次成功更新的一致状态。同 ID 文档更新未提供新向量时删除旧向量。普通 BM25 查询不需要嵌入客户端；向量查询必须显式提供，只有宿主主动选择本地哈希时才使用 `HashEmbeddingClient`。

| 数据对象 | 字段与公开方法 | 副作用与失败 |
| --- | --- | --- |
| `Chunk` | content、content_with_context、source、heading_path、chunk_index、content_hash、metadata；`to_dict()` 返回字典 | 仅序列化，复制 metadata |
| `SourceDocument` / `IngestionResult` | 分别为 id/text/source/metadata、documents/sources/errors | 数据容器，无读写 |
| `KnowledgeDocument` | id、text、source、metadata | 可检索数据，不持有存储资源 |
| `KnowledgeFilter` | namespace、metadata、source、source_prefix、allowed_acl_tags；`matches(document) -> bool` | 构造/匹配检查标签字符串列表，非法时 `TypeError`；元数据/命名空间/来源过滤不代替授权 |
| `KnowledgeSearchRequest` | query、top_k=5、candidate_k=30、filters=None、min_score=None、include_trace=False | None 表示不显式指定阈值；请求数据，不自动查询 |
| `RetrievalResult` | id/text/score/retrieval，可选 source/metadata/citation/highlights；`to_dict()` | 返回字典，将显示分数舍入至四位小数 |
| `RetrievalTrace` | query、rewritten_queries、candidate_count、returned_count、filtered、reranked；`to_dict()` | 返回追踪数据，不触发检索 |
| `KnowledgeSearchResponse` | results、trace=None、ranked=False、metadata={}；`to_dict()` | 序列化结果、可选追踪、ranked 和 metadata |

## 资源选择与职责

| 输入场景 | 使用方式 | 配置归属 |
| --- | --- | --- |
| 需要持续更新、持久化的文件知识库 | 挂载文索 `knowledge.index` | 文索负责目录、解析、分块、索引、召回和内部重排；Agent 配置 candidate_k、检索过滤、include_trace |
| 宿主直接提供内存文档或业务索引 | `knowledge.documents` 或自定义 `knowledge.index` | 保留对应资源契约，无需安装文索 |
| 插件直接导入本地资料 | `sources` | 插件的 chunk_size、chunk_overlap、metadata 控制导入；query_rewrite、rerank 控制自建索引 |

同一资料只选择一种导入路径；文索接入时不要重复配置 sources 或再次挂载同一批 documents。文索模型和排序配置放在文索配置中，不在 Agent YAML 重复配置。现有内存索引和宿主向量资源入口继续服务各自用途，本次不删除其公开接口。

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

这里的 host、template、models 已由宿主装配；模板启用 knowledge 和执行策略，并授权 `knowledge_read`。模板不再对同一资料配置 `sources`。完整可运行示例见 [run_wensuo.py](../../../../../examples/03_rag_agent/run_wensuo.py)。工厂必须在调用时创建新的 `KnowledgeBase`，不能返回其他线程已创建的实例；工厂返回资源的关闭责任交给此适配器，宿主负责关闭适配器。

| 接口 | 返回与失败 | 副作用与生命周期 |
| --- | --- | --- |
| `WenSuoKnowledgeIndex(factory, *, max_pending=8)` | 不可调用工厂抛 TypeError；非正整数容量抛 ValueError；须在运行中的事件循环构造 | 建立单线程执行器，首次操作才在该线程调用工厂；容量包括正在运行和已提交排队的查询 |
| `await search_with_trace(request, top_k=5, candidate_k=30)` | `KnowledgeSearchResponse`；request 可为请求对象或字符串；请求对象的字段优先；文索和工厂异常直接传播 | 严格同步、检索、组装均在创建文索实例的线程执行；可能更新派生索引和解析/向量缓存，不写 gaps |
| `await search(request, top_k=5, candidate_k=30)` | `list[RetrievalResult]`，与上述查询相同；空命中返回 [] | 完整状态请使用 search_with_trace |
| `await aclose()` / 异步上下文退出 | 完成关闭；后台查询及关闭失败以异常组报告 | 拒绝新查询，等已提交工作完成，再同线程关闭资源和回收执行器；取消关闭等待者不取消清理；资源关闭失败保留线程供 aclose 重试 |
| 异步上下文进入 / 后续操作 | 跨事件循环或已关闭使用抛 RuntimeError | Host/Agent 关闭不关闭宿主挂载的 index；先关闭 Host，再关闭 index |

等待容量时取消不会提交查询；提交后取消只停止等待，后台同步/查询可能继续并写入派生索引。宿主须在事件循环退出前 await aclose；关闭会报告取消后发生的后台错误，不宣称线程计算已被强制中止。此资源以文件为事实来源，提供查询与阅读，不冒充支持文档 CRUD 的 `KnowledgeIndexStore`。搜索与阅读共享容量、取消处理和关闭队列。同步和重建管理使用文索公开 SDK。

每次查询固定 `strict=True`、`record_gaps=False`、`missing_scope="filtered"`。解析失败或锁冲突直接失败，不以部分结果或旧索引成功返回。严格查询持写锁覆盖同步和检索；本适配器串行处理同一实例的查询，其他写入者的锁冲突仍会报错。`knowledge_search` 的只读声明指不修改源文档；派生索引及缓存仍可能变化。

过滤映射：`namespace` → 文索 scope，`source` → 精确 doc_id，`source_prefix` → 路径前缀；来源均为知识库根目录内的相对路径。非空任意 metadata 和 allowed_acl_tags 无等价契约，抛 ValueError，不能静默忽略或映射成普通标签。宿主应把工厂绑定到已授权的资料根目录；模型传入的过滤不是授权。需要更复杂访问控制时由宿主提供符合契约的检索资源。

`candidate_k` 逐请求传给文索 candidates，`include_trace` 控制诊断。省略 min_score 时传 None，文索决定是否使用重排默认阈值；显式 0 仍为零概率阈值，未配置重排会报错。不能把融合分当概率。插件的 query_rewrite、rerank 和 knowledge.embedding 配置用于插件自建索引；文索查询策略由宿主配置文索资源，不会再执行一次插件重排。

文索响应设置 `ranked=True`：单来源直接保留后端顺序，后端负责落实请求阈值。多来源仍按各来源排名做 RRF，最终 score 是融合分；结果 metadata 中的 backend_rank、backend_score 保留文索原排名和原分数。普通 `ranked=False` 响应继续按分数排序和过滤。

响应 metadata 保存 backend、stale、sync_status、score_kind、missing_identifiers、query、schema_version 和可选 diagnostics，即使 results 为空也保留。工具结果的 sources 数组承载这些后端元数据，trace 则保持可选。模型可见文本包含同步状态、缺失标识符、分数类型及每项 citation；citation 保留文档/分块 ID、标题路径、位置和 doc_sha256。truncated 会明确提示，位置指向完整原文范围。后续按下节的版本绑定阅读接口核对原文。模型侧突出文档标题并精简同步状态，完整诊断保留在结构化 sources 中；仅在 include_trace 启用时展示命中分数。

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
