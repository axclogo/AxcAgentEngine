# 媒体生成作业与预算

注册身份及依赖见 [manifest.json](manifest.json)。runtime 入口提供服务；behavior 入口仅增加 Agent 工具并需要对应服务，两者均不自动注册。YAML 只接受 `enabled`；凭据、预算、可执行文件和数据库通过宿主对象注入，不写入 YAML。

通过宿主注入的 GenerationProvider 管理图像、视频、音频、转写作业。仅宿主 authorize(request) 可取得最高报价并预留预算；Agent 工具只能提交、读取、刷新、取消已授权作业。金额使用宿主选定币种的整数微单位，不使用浮点金额。

宿主持有 SQLiteJobStore、供应商客户端和 GenerationService(store, providers, budget=..., currency=...)，挂载 generation_plugin(service)。供应商 submit 必须使用给定幂等键，lookup 必须可按同一键核对。输出为供应商引用，制作链需要已落地的工作区文件。本插件不内置供应商 SDK、密钥管理、网络客户端或自动下载。

无服务依赖，提供 media.generation.v1。contracts.py 公开 GenerationPort、GenerationProvider 及 DTO。提交异常、取消或超时保留 submitting/cancel_pending 状态及预算，收到回执才能结算；不自动重提，lookup 返回 None 不代表已证明未提交。供应商超额费用先保留实际回执，再明确报错。

从 `host.py` 显式导入的宿主接口：`GENERATION`, `GenerationJob`, `GenerationObservation`, `GenerationPort`, `GenerationProvider`, `GenerationRequest`, `GenerationResult`, `GenerationService`, `MediaGenerationPlugin`, `Quote`, `SQLiteJobStore`, `generation_plugin`

可执行装配与本地验证见 [工作站验收](../../../../tests/video_workstation/test_host.py)。串行执行 `.venv/bin/python -m pytest tests/video_workstation -q`。测试使用确定性供应商及小型单线程媒体素材，不代表真实生成供应商已经验收。

Agent 工具还需显式配置 `runtime.allowed_capabilities`，只授予所需的 `media_generation_read` / `media_generation_write`（审查插件只有 `_read`）。注册或启用插件不等于授予权限。运行时工厂不接管注入资源，不同应用使用独立工作区及数据库。

供应商 `submit(request, idempotency_key, quote)` 收到固定报价，必须执行币种、有效期和最高费用约束；终态回执携带最终累计费用。`inspect(job_id)` 只读查询供应商证据，供任务核对使用；`refresh(job_id)` 才更新账本。缺少回执仍表示未知。宿主授权方法不会暴露为 Agent 工具。

## 精确提案、批次与能力校验

`propose(request)` 返回 `GenerationProposal`，不授权、不提交。仅宿主 `authorize_batch(proposals)` 可原子预留整批精确报价请求：全部成功或全部失败，返回持久 `GenerationBatch`。read_batch/advance_batch/cancel_batch 串行推进并跨重启保存原作业 ID。挂载 `generation_batches_plugin(service)` 提供 `GENERATION_BATCHES` / `GenerationBatchPort`；[GenerationBatchesPlugin](../media_generation_batches/README.zh-CN.md) 只开放不含授权的工具。未知作业报错会停止本次批次推进，不静默继续其他收费操作。

`CatalogProvider(provider, models)` 只校验宿主已选的 `ModelCapability`：模型、类型/操作、JSON Schema 参数、参考素材数量及角色索引。它是校验包装器，不是供应商选择器、凭据库或新模型注册中心。`reference_roles` 通过固定 references 的索引表达首尾帧、蒙版、角色/场景参考；真实能力必须由选定供应商提供，不能凭名称推测。

类型包括文本、图片、视频、音频、转写、深度与网格；操作包括生成、图片编辑、超分、字幕/水印擦除、匿名化、转写、翻译、语音、深度及多视角。这些是交给宿主供应商执行的请求，不等于内置了 AI 模型。真实接入需要适配器完成对应操作、下载、取消及费用回执；能力表在收费前拒绝不支持的组合。转写结果交给字幕加工时必须采用该插件明确的 segments 结构。已有文本模型选择仍由宿主复用。

额外宿主导出：`GENERATION_BATCHES`、`GenerationBatch`、`GenerationBatchPort`、`GenerationProposal`、`CatalogProvider`、`ModelCapability`、`generation_batches_plugin`。见[批次与模型路由测试](../../../../tests/video_workstation/test_batches_creative.py)。
