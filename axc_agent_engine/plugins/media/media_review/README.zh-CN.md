# 绑定哈希的媒体审查

注册身份及依赖见 [manifest.json](manifest.json)。runtime 入口提供服务；behavior 入口仅增加 Agent 工具并需要对应服务，两者均不自动注册。YAML 只接受 `enabled`；凭据、预算、可执行文件和数据库通过宿主对象注入，不写入 YAML。

只检查显式配置的视频/音频流、尺寸及时长；时长使用明确容差。尺寸及时长可选，宽高必须成对，至少启用一项检查。默认仍要求视频和音频流。返回事实、规则、问题和文件哈希。语义审查需显式启用并提供宿主 SemanticReviewer 及非空创作要求。技术检查通过不等于叙事、画面或声音质量已验收。

在 media.processing.v1 供应方之后挂载 review_plugin(reviewer=None)。插件构造轻量服务，通过自身作用域借用处理能力；注入的审片器仍由宿主持有。不创建模型密钥或供应商客户端，不把审片暗中等同于任务验收。

需要 media.processing.v1，提供 media.review.v1。contracts.py 显式公开 ReviewPort、SemanticReviewer 及 DTO。语义资源缺失报错，审片异常直接传播；最终任务验收仍归 task_runtime 和验收器。

从 `host.py` 显式导入的宿主接口：`REVIEW`, `Finding`, `FindingLocation`, `MediaReviewPlugin`, `ReviewPort`, `ReviewReport`, `ReviewRules`, `SemanticReviewer`, `review_plugin`

可执行装配与本地验证见 [工作站验收](../../../../tests/video_workstation/test_host.py)。串行执行 `.venv/bin/python -m pytest tests/video_workstation -q`。测试使用确定性供应商及小型单线程媒体素材，不代表真实生成供应商已经验收。

Agent 工具还需显式配置 `runtime.allowed_capabilities`，只授予所需的 `media_review_read` / `media_review_write`（审查插件只有 `_read`）。注册或启用插件不等于授予权限。运行时工厂不接管注入资源，不同应用使用独立工作区及数据库。

## 独立媒体使用

不需要项目、生成、制作或 EO 服务。只挂载 `processing_plugin(processor)` 和 `review_plugin(...)`，需要 Agent 操作时再注册行为工具。

- 音频检查：`ReviewRules(require_video=False, duration=2.0)`。
- 静态图像检查：`ReviewRules(require_audio=False, width=640, height=360)`。
- 完整视频检查：`ReviewRules(duration=5.0, width=1280, height=720)`。

`Finding` 包含预期值、实际值、可选的 `FindingLocation`（相对被审查媒体的秒数、组成部分、素材标识、音轨/帧索引）和证据引用。全局问题可以没有定位，不能伪造时间点。证据引用是宿主提供的引用，不会自动下载字节或变成任务产物；EO 需要证据字节时，由宿主提供读取工具或显式发布到任务产物库。镜头/分镜映射归制作层，不进入通用媒体审查服务。

见 [独立媒体验证](../../../../tests/video_workstation/test_reusable_media.py)。

`FindingLocation.region` 可把问题定位到帧内矩形。media_processing 的联系表、音频及帧提取工具可先补齐证据再修正，语义审查器必须实际读取证据。现有辅助文本模型接口本身不编码图片/音频输入；公共多模态适配需走[单独接入评估](../../video/video_production/INTEGRATION_REVIEW.txt)。
