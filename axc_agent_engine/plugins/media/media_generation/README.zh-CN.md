# 媒体生成作业与预算

注册身份及依赖见 [manifest.json](manifest.json)。runtime 入口提供服务；behavior 入口统一增加单作业与批次 Agent 工具，并同时需要两个服务，两者均不自动注册。YAML 只接受 `enabled`；凭据、预算、可执行文件和数据库通过宿主对象注入，不写入 YAML。

通过宿主注入的 GenerationProvider 管理图像、视频、音频、转写作业。仅宿主 authorize(request) 可取得最高报价并预留预算；Agent 工具可以提出精确报价，并提交、读取、核对、刷新、取消宿主已授权作业或批次，不能授权费用。金额使用宿主选定币种的整数微单位，不使用浮点金额。

宿主持有 SQLiteJobStore、供应商客户端和 GenerationService(store, providers, budget=..., currency=...)，使用 Agent 工具时，对同一个 service 显式挂载 `generation_plugin(service)` 和 `generation_batches_plugin(service)`。供应商 submit 必须使用给定幂等键，lookup 必须可按同一键核对。输出为供应商引用，制作链需要已落地的工作区文件。本插件不内置供应商 SDK、密钥管理、网络客户端或自动下载。

两个 runtime 入口均无服务依赖，分别提供 `media.generation.v1` 和 `media.generation.batches.v1`。Agent 行为同时需要两者，缺少任一服务即在激活时失败，不部分注册工具。contracts.py 公开 GenerationPort、GenerationProvider 及 DTO。提交异常、取消或超时保留 submitting/cancel_pending 状态及预算，收到回执才能结算；不自动重提，lookup 返回 None 不代表已证明未提交。供应商超额费用先保留实际回执，再明确报错。

从 `host.py` 显式导入的宿主接口：`GENERATION`, `GenerationJob`, `GenerationObservation`, `GenerationPort`, `GenerationProvider`, `GenerationRequest`, `GenerationResult`, `GenerationService`, `MediaGenerationPlugin`, `Quote`, `SQLiteJobStore`, `generation_plugin`

可执行装配与本地验证见 [工作站验收](../../../../tests/video_workstation/test_host.py)。串行执行 `.venv/bin/python -m pytest tests/video_workstation -q`。测试使用确定性供应商及小型单线程媒体素材，不代表真实生成供应商已经验收。

Agent 工具还需显式配置 `runtime.allowed_capabilities`，只授予所需的 `media_generation_read` / `media_generation_write`。注册或启用插件不等于授予权限。运行时工厂不接管注入资源，不同应用使用独立工作区及数据库。

供应商 `submit(request, idempotency_key, quote)` 收到固定报价，必须执行币种、有效期和最高费用约束；终态回执携带最终累计费用。`inspect(job_id)` 只读查询供应商证据，供任务核对使用；`refresh(job_id)` 才更新账本。缺少回执仍表示未知。宿主授权方法不会暴露为 Agent 工具。

## 精确提案、批次与能力校验

`propose(request)` 返回 `GenerationProposal`，不授权、不提交。仅宿主 `authorize_batch(proposals)` 可原子预留整批精确报价请求：全部成功或全部失败，返回持久 `GenerationBatch`。read_batch/advance_batch/cancel_batch 串行推进并跨重启保存原作业 ID。挂载 `generation_batches_plugin(service)` 提供 `GENERATION_BATCHES` / `GenerationBatchPort`；`MediaGenerationPlugin` 统一开放单作业与批次工具，不开放费用授权。未知作业报错会停止本次批次推进，不静默继续其他收费操作。

`CatalogProvider(provider, models)` 只校验宿主已选的 `ModelCapability`：模型、类型/操作、JSON Schema 参数、参考素材数量及角色索引。它是校验包装器，不是供应商选择器、凭据库或新模型注册中心。`reference_roles` 通过固定 references 的索引表达首尾帧、蒙版、角色/场景参考；真实能力必须由选定供应商提供，不能凭名称推测。

类型包括文本、图片、视频、音频、转写、深度与网格；操作包括生成、图片编辑、超分、字幕/水印擦除、匿名化、转写、翻译、语音、深度及多视角。这些是交给宿主供应商执行的请求，不等于内置了 AI 模型。真实接入需要适配器完成对应操作、下载、取消及费用回执；能力表在收费前拒绝不支持的组合。转写结果交给字幕加工时必须采用该插件明确的 segments 结构。已有文本模型选择仍由宿主复用。

额外宿主导出：`GENERATION_BATCHES`、`GenerationBatch`、`GenerationBatchPort`、`GenerationProposal`、`CatalogProvider`、`ModelCapability`、`generation_batches_plugin`。见[批次与模型路由测试](../../../../tests/video_workstation/test_batches_creative.py)。

## 职责与装配边界

| 归属 | 职责 |
| --- | --- |
| `MediaGenerationPlugin` | 一个 Agent 注册及 YAML 开关，提供五个单作业工具和四个报价/批次工具，显式声明权限 |
| `GenerationPort` | 已授权单作业的读取、核对、提交、刷新与取消 |
| `GenerationBatchPort` | 报价提案及已授权批次的读取、推进与取消 |
| `GenerationService` + `SQLiteJobStore` | 共用预算账本、精确授权、原始作业 ID 和持久回执；批次推进复用单作业操作 |
| 宿主 | 批准费用、注入供应商/存储/预算、管理凭据、落地输出文件及关闭资源 |

批次不另建供应商客户端、账本、调度器或推理循环。生成请求不修改视频工程，不处理本地媒体，不审查质量，也不代表任务验收；这些职责仍由各自插件承担。报价提案不等于已授权作业。

工具适配层只校验请求、调用明确绑定的单作业/批次接口并序列化回执，两组工具共用这一条适配路径；授权、费用结算和作业状态变更仍在服务/存储层。只读能力不能提交单作业，也不能推进批次。

两个服务契约和 runtime 工厂继续允许宿主分别使用，签名及服务 ID 不变。既有 runtime 注册 ID `media_generation_batches.runtime` 属于本插件清单的 `batches_runtime` 入口，不代表独立插件目录，也不是被删除行为的兼容别名。

宿主对已构造的同一个 `service` 使用 `runtime_plugins=(generation_plugin(service), generation_batches_plugin(service))`，注册 `MediaGenerationPlugin`，YAML 仅启用 `plugins.media_generation: {enabled: true}`，并按需授予 `media_generation_read` / `media_generation_write`。英文 README 中给出对应导入片段。

九个工具为 `media_generation_read`、`media_generation_inspect`、`media_generation_submit`、`media_generation_refresh`、`media_generation_cancel`、`media_generation_propose`、`media_generation_batch_read`、`media_generation_batch_advance`、`media_generation_batch_cancel`，不包含授权工具。工具名、请求参数、作业/批次 ID 和持久化结构保持不变。

行为通过自身 Agent 作用域取得两个服务，关闭时释放借用；runtime 工厂不关闭宿主注入的服务、数据库或供应商。非法输入、缺失服务、持久化和供应商错误直接传播。未知提交会停止批次推进，保留原作业 ID 与预算，供显式核对。

[公开宿主行为验收](../../../../tests/video_workstation/test_generation_behavior.py) 覆盖报价不预留预算、宿主授权、九个工具、持久恢复、取消回执、缺失依赖、旧入口拒绝、只读权限和资源归属。确定性供应商仅验证编排，不证明真实供应商生成质量。迁移步骤见 [MIGRATION](../../../../docs/MIGRATION.md#媒体生成行为合并版本号不变)。

## 等待供应商期间取消

提交与刷新按作业跟踪请求，不在服务级网络锁内等待。`cancel(job_id)` 记录取消意图，取消并等待该作业的本地请求结束，再用原始幂等键调用供应商取消。同一作业的并发取消共用一次操作；取消等待者不会撤销已提出的停止。同一活跃作业的其他提交/刷新抛 `StateConflictError`，无关作业不阻塞其取消。本地请求清理及 SQLite 取消意图写入错误，会在尝试远端取消后报告；不会关闭宿主持有的供应商客户端或存储。

供应商须使本地异步请求可取消，并在提交回执丢失时仍按 `cancel(idempotency_key)` 核对取消；该契约不要求先取得远端作业 ID。如果供应商暂时无法定位或确认操作，错误直接传播，作业保持 `cancel_pending` 并保留全部预算；返回 running 回执也保持 `cancel_pending`。这两种情况均不表示远端计算已经停止。之后显式 cancel 或 refresh 继续核对同一个键，存储重开后同样如此，禁止重新提交；只有终态回执才能按实际费用结算。如果取消意图持久化本身失败，报告该错误并以最后成功存储的状态为准，但仍继续停止本地请求并尝试供应商取消。

无法中断本地请求或停止远端执行的适配器，不满足完整急停验收。本插件不会伪造远端终止、强关宿主客户端或隐藏未知费用。`tests/video_workstation/test_generation_cancellation.py` 通过确定性公开宿主流程验证控制、持久回执、重启及失败行为，不证明真实供应商的停止能力。
