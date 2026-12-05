# 持久视频生产编排

注册身份及依赖见 [manifest.json](manifest.json)。runtime 入口提供服务；behavior 入口仅增加 Agent 工具并需要对应服务，两者均不自动注册。YAML 只接受 `enabled`；凭据、预算、可执行文件和数据库通过宿主对象注入，不写入 YAML。

固定一个项目版本及显式授权的生成作业。advance() 有限推进生成、渲染、审查，远程作业未完成时直接返回。显式时间线使用已选素材；未提供时间线时使用分镜顺序。ready 只表示已审查的候选成片，不表示任务验收。执行、重试及验收继续复用 ReAct/POR 与 task_runtime。

宿主挂载 production_plugin(SQLiteProductionStore(Path(...))) 并持有数据库。所需服务从运行时作用域借用；宿主决定推进节奏，每个制作数据库使用一个写入宿主。不设后台轮询、工作池或新推理循环。取消保留既有产物；新项目版本/候选素材使用新的制作记录及输出路径。

需要 video.projects.v1、media.generation.v1、media.processing.v1、media.review.v1，提供 video.production.v1。渲染回执丢失会停在 rendering：仅宿主 reconcile_render(id, 已核实媒体) 或 retry_render(id) 可处理，不自动覆盖或伪造成功。生成未知状态使用原作业 ID 只读核对。审查拒绝是终态，修订需新版本。致命异常直接传播，持久进度保留。

从 `host.py` 显式导入的宿主接口：`PRODUCTION`, `PRODUCTION_RULE_SCHEMA`, `ProductionPort`, `ProductionRecord`, `ProductionSpec`, `SQLiteProductionStore`, `VideoProductionPlugin`, `production_plugin`, `production_verifier`

可执行装配与本地验证见 [工作站验收](../../../../tests/video_workstation/test_host.py)。串行执行 `.venv/bin/python -m pytest tests/video_workstation -q`。测试使用确定性供应商及小型单线程媒体素材，不代表真实生成供应商已经验收。

Agent 工具还需显式配置 `runtime.allowed_capabilities`，只授予所需的 `video_production_read` / `video_production_write`（审查插件只有 `_read`）。注册或启用插件不等于授予权限。运行时工厂不接管注入资源，不同应用使用独立工作区及数据库。

独立任务验收由宿主把 `production_verifier(production, processing)` 和 `PRODUCTION_RULE_SCHEMA` 注册到现有 `VerifierRegistry`。从宿主持有的子作用域取得两个服务，验收期间保留借用，宿主关闭前释放。候选结果必须精确为 `{ "production_id": "...", "sha256": "..." }`；验收规则固定制作 ID 和 `require_semantic`。验收器重新探测实际文件，通过任务验收记录持久化证据；不会自动把 MP4 归档到任务产物库，文件保留或发布由宿主显式负责。见 [任务验收测试](../../../../tests/video_workstation/test_task_acceptance.py)。

生成明确失败或取消会把制作记为 `failed` 并抛错；其他运行错误保留中断阶段，等待显式修复。Agent 的 `advance` 不开放宿主专用渲染核对/重试权限。真实供应商及语义模型验收仍需 真实宿主资源。

每次推进只创建一个被调用方等待的请求任务，串行执行；取消制作会先取消并等待当前请求，再核对远程作业取消结果。宿主关闭通过作用域 before_close 停止请求并拒绝新写入，不关闭宿主的数据库、供应商或媒体处理器。

## EO 接入与领域边界

EO 已由 task_runtime 提供：`submit_task_result` 只提交候选，独立验收与宿主尝试预算决定是否通过、能否重试。本插件不新建循环，不改写受保护的 `evaluation_feedback`。复杂任务由 POR 规划，具体工具由现有 ReAct 执行。

制作验收器对被拒绝的候选同样保留完整审查：失败检查、预期/实际值、问题定位、证据引用、固定项目版本及声明时间线与来源素材/镜头的映射。处理器或审片器异常直接传播，不转换成质量反馈。证据不足时先读取证据，引用本身不等于证据内容。

被拒绝的制作保持终态。修正使用新的项目版本、制作 ID 和输出路径，复用有效输入及原生成作业 ID。契约固定 `production_id` 时，提交不同制作不能通过；宿主必须通过现有任务接口授权后继契约。不得降低验收规则或把旧尝试产物冒充新交付。只有任务状态为 `accepted` 才报告交付已验收。

这是可复用的视频领域编排，不是通用媒体处理的必选依赖。简单裁切、画面裁剪、音频提取只需 media_processing，按需加 media_review。见 [EO 接入测试](../../../../tests/video_workstation/test_eo.py)；受控模型验证反馈消费与目标边界，不代表真实语义修正质量。

`advance` 在提交生成前核对已选本地素材的哈希；进入 `rendering` 前，将全部渲染输入（含生成结果、音乐、字幕）的 `input_hashes` 持久化。`retry_render` 在重启后重新核对这些哈希，素材变化时要求新制作，不能悄悄改变原制作的输入。宿主文件在操作期间必须保持不可变。`reconcile_render` 核实已有输出回执，不重建成片。见 [输入恢复测试](../../../../tests/video_workstation/test_production_inputs.py)。

项目片段/分镜的原声音量传入渲染；`ProductionSpec.music_volume` 独立控制背景音量，默认 0.2、范围 0–2。验收证据包含固定输入哈希、按帧对齐的实际输出区间及原始源片段规格。质量规则继续使用原请求时长和容差，帧对齐不会放宽验收契约。

## 工作台能力的插件组合

本组包含 10 个显式可选插件目录。生成统一单作业与批次工具；加工、编辑和创作工具使用各自 behavior 清单，符合现有注册器约定；不修改注册器来支持同包额外行为入口。

| 插件 | 当前职责 |
| --- | --- |
| media_assets | 本地素材库、搜索/标签、容量、显式历史引用保护 |
| media_generation | 单作业/批次服务与统一工具、精确报价、共用预算及原作业恢复 |
| media_processing | 图片/音视频加工、多轨、字幕、工程导出及 transforms 服务 |
| media_transforms | 图片、预览、联系表、字幕文件和归档工具 |
| media_review | 技术检查、注入语义审片器、定位与证据 |
| media_workflow | 可复用配方、输入/输出引用、持久执行、取消和恢复 |
| video_project | 分镜、角色/场景参考、版本、标注和编辑文档 |
| video_editing | 编辑器无关命令、项目版本与共享撤销/重做工具 |
| video_creative | 用已选引擎模型生成提示词、分镜、素材描述和字幕译文草稿 |
| video_production | 固定版本制作、独立审查及现有任务验收器 |

装配与关闭顺序见[公开宿主样例](../../../../tests/video_workstation/suite.py)；行为注册见[完整工具装配测试](../../../../tests/video_workstation/test_batches_creative.py)。样例供应商只供离线验证，生产必须替换为真实宿主服务。不涉及媒体流程的宿主无需启用这些插件。

`edit_timeline` 渲染时将素材 ID 解析为固定版本路径；生成制作检查镜头提示词、参考素材及首尾帧角色，提交收费请求前核对这些素材哈希。审查 brief 包含固定项目的剧本、风格、分镜与编辑要求，不只传剧本一句话。`ProductionSpec.subtitle_mode/caption_style` 明确选择软字幕或烧录；位置、音轨和文本样式以编辑文档为准。

参考 [BeefTV 固定版本](https://github.com/glanderness/BeefTV/tree/5b748ef074b122ef331e1efc851b4bafa117e59d) 的 features、storyboard-operations、timeline-to-ffmpeg、timeline-canonical-plan、timeline-fcpxml 及 render_hang_regression_test：本地媒体、分镜、时间线、复用配方、素材库和工程归档均有对应实现。持续推进使用配方/制作记录，EO/POR/ReAct 仍属于现有引擎。

真实图片/视频生成、ASR/TTS、超分、擦除、匿名化、深度、多视角需要供应商适配器；当前请求与持久流程不等于已经提供这些算法。真实语义审片同样需要宿主服务。继续复用已有模型选择及公开供应商契约。界面、账户、云素材/Eagle 连接和交互 3D 视图归宿主，不能把插件称为已经交付整个参考应用。FCPXML 交换范围见媒体处理文档；完整渲染数据由归档 JSON 保留。

## 宿主接入要求

真实供应商适配器必须实现所选操作，跨重启保留原始幂等键，并报告真实取消状态和累计费用。输出须完整下载到宿主工作区后才能声明本地完成；远程 URL 不是本地文件。回执未知不得触发再次收费提交。所选参考角色和模型能力必须传到供应商 API。凭据、外部客户端及产物发布仍归宿主。

语义审查器必须实际读取证据，并使用具备相应能力的模型或服务；辅助文本模型接口本身不编码图片或音频。真实供应商质量、语义审片和原生剪辑软件导入需要使用真实资源单独验收，确定性样例仅验证运行流程。
