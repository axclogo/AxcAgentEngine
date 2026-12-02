# 视频项目与版本

注册身份及依赖见 [manifest.json](manifest.json)。runtime 入口提供服务；behavior 入口仅增加 Agent 工具并需要对应服务，两者均不自动注册。YAML 只接受 `enabled`；凭据、预算、可执行文件和数据库通过宿主对象注入，不写入 YAML。

保存剧本、角色参考、场景、分镜、不可变素材引用及顺序时间线。写入必须带 expected_revision，0 表示新建；恢复旧版会追加新版，保留历史。重复 ID、悬空引用在写入前拒绝。

宿主显式构造 SQLiteProjectStore(Path(...))，挂载 project_plugin(store)，在 host.close() 后关闭存储。素材路径指向宿主管理的文件；保存项目不会复制、下载或删除素材。

无服务依赖，提供 video.projects.v1。contracts.py 中 ProjectPort 及 DTO 是公开跨插件契约。

从 `host.py` 显式导入的宿主接口：`PROJECTS`, `Asset`, `Character`, `Clip`, `Project`, `ProjectPort`, `Revision`, `SQLiteProjectStore`, `Scene`, `Shot`, `VideoProjectPlugin`, `project_plugin`

可执行装配与本地验证见 [工作站验收](../../../../tests/video_workstation/test_host.py)。串行执行 `.venv/bin/python -m pytest tests/video_workstation -q`。测试使用确定性供应商及小型单线程媒体素材，不代表真实生成供应商已经验收。

Agent 工具还需显式配置 `runtime.allowed_capabilities`，只授予所需的 `video_project_read` / `video_project_write`（审查插件只有 `_read`）。注册或启用插件不等于授予权限。运行时工厂不接管注入资源，不同应用使用独立工作区及数据库。

时间线 `Clip.crop` 使用媒体处理的 `CropRegion` 数据契约；仅保存项目不需要挂载处理服务。修订时复用未变化的素材和已授权生成作业，只将受影响片段的改动保存到新版本；制作固定该版本，不改写旧版。

`Clip.audio_volume` 与 `Shot.audio_volume` 将原声音量选择保存在项目版本中：默认 1，范围 0–2，0 表示静音。时长描述请求的源时间区间，处理器按指定帧率对齐累计输出切点。`timeline` 是顺序形式；`edit_timeline` 是与其互斥的多轨形式。

## 分镜与多轨版本

`edit_timeline: Timeline` 保存通用媒体编辑文档，媒体 source 使用项目 asset ID，制作时才解析为路径。Shot 同时保存图片提示词、旁白/对白、景别、机位/运镜、参考图及首尾帧素材 ID；角色和场景参考必须指向已有素材，首尾帧必须是图片。项目 style 和 Annotation 保存风格、标注文本、素材位置、时间/矩形及解决状态；素材还保留许可和原生成作业 ID。Annotation 也从 host.py 导出。

`video_storyboard_edit` 通过 expected_revision 原子追加、更新或删除分镜行，共用项目引用校验，不删除底层文件。允许素材库清理前，宿主须用 [media_assets](../../media/media_assets/README.zh-CN.md) 对历史版本引用 pin；项目存储本身不复制或保护外部文件。创作草稿和提示词优化使用独立 [video_creative](../video_creative/README.zh-CN.md) 行为，复用引擎已选模型。
