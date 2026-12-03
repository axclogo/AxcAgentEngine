# 视频项目与版本

注册身份及依赖见 [manifest.json](manifest.json)。runtime 入口提供服务；behavior 入口仅增加 Agent 工具并需要对应服务，两者均不自动注册。YAML 只接受 `enabled`；凭据、预算、可执行文件和数据库通过宿主对象注入，不写入 YAML。

保存剧本、角色参考、场景、分镜、不可变素材引用及顺序时间线。写入必须带 expected_revision，0 表示新建；恢复旧版会追加新版，保留历史。重复 ID、悬空引用在写入前拒绝。

宿主显式构造 SQLiteProjectStore(Path(...))，挂载 project_plugin(store)，在 host.close() 后关闭存储。素材路径指向宿主管理的文件；保存项目不会复制、下载或删除素材。

无服务依赖。项目 runtime 提供 `video.projects.v1`；可选编辑 runtime 提供 `video.project_editing.v1`。`contracts.py` 中的 `ProjectPort`、`ProjectEditingPort`、相关 DTO 和 `editing_protocol` 是公开跨插件契约。

完整宿主导出见 [host.py](host.py)，原项目接口不变。编辑能力新增 `EDITING`、`EditCommand`、`EditReceipt`、`EditState`、`ProjectEditingPort`、`editing_protocol`、`project_editing_plugin` 及 `SQLiteProjectStore` 的三个编辑方法。

可执行装配与本地验证见 [工作站验收](../../../../tests/video_workstation/test_host.py)。串行执行 `.venv/bin/python -m pytest tests/video_workstation -q`。测试使用确定性供应商及小型单线程媒体素材，不代表真实生成供应商已经验收。

Agent 工具还需显式配置 `runtime.allowed_capabilities`，只授予所需的 `video_project_read` / `video_project_write`（审查插件只有 `_read`）。注册或启用插件不等于授予权限。运行时工厂不接管注入资源，不同应用使用独立工作区及数据库。

时间线 `Clip.crop` 使用媒体处理的 `CropRegion` 数据契约；仅保存项目不需要挂载处理服务。修订时复用未变化的素材和已授权生成作业，只将受影响片段的改动保存到新版本；制作固定该版本，不改写旧版。

`Clip.audio_volume` 与 `Shot.audio_volume` 将原声音量选择保存在项目版本中：默认 1，范围 0–2，0 表示静音。时长描述请求的源时间区间，处理器按指定帧率对齐累计输出切点。`timeline` 是顺序形式；`edit_timeline` 是与其互斥的多轨形式。

## 分镜与多轨版本

`edit_timeline: Timeline` 保存通用媒体编辑文档，媒体 source 使用项目 asset ID，制作时才解析为路径。Shot 同时保存图片提示词、旁白/对白、景别、机位/运镜、参考图及首尾帧素材 ID；角色和场景参考必须指向已有素材，首尾帧必须是图片。项目 style 和 Annotation 保存风格、标注文本、素材位置、时间/矩形及解决状态；素材还保留许可和原生成作业 ID。Annotation 也从 host.py 导出。

`video_storyboard_edit` 通过 expected_revision 原子追加、更新或删除分镜行，共用项目引用校验，不删除底层文件。允许素材库清理前，宿主须用 [media_assets](../../media/media_assets/README.zh-CN.md) 对历史版本引用 pin；项目存储本身不复制或保护外部文件。创作草稿和提示词优化使用独立 [video_creative](../video_creative/README.zh-CN.md) 行为，复用引擎已选模型。

## 编辑器无关的编辑协议

`axc.video.edit/1` 是项目命令信封。内部 `patch` 数组采用 [RFC 6902 JSON Patch](https://www.rfc-editor.org/rfc/rfc6902)，支持 add/remove/replace/move/copy/test 六种操作；路径采用 [RFC 6901 JSON Pointer](https://www.rfc-editor.org/rfc/rfc6901)。完整信封是普通 JSON，仅补丁数组本身使用 `application/json-patch+json`。`editing_protocol()` 每次返回独立的项目、命令、回执、状态 JSON Schema，以及操作和单位约定。命令序列化应使用 `model_dump(mode="json", by_alias=True)` 或 `model_dump_json(by_alias=True)`，保留标准 `from` 字段。未知协议版本或信封字段直接拒绝；补丁操作中的未知成员按 RFC 6902 忽略。

[OpenTimelineIO](https://opentimelineio.readthedocs.io/en/latest/tutorials/otio-file-format-specification.html) 定义剪辑工程交换，不等于这里的命令与事务协议。这里没有 OTIO 导入/导出器。已有 [FCPXML/素材包导出](../../media/media_processing/README.zh-CN.md) 属于独立交换能力。统一项目保存分镜、素材、标注和现有多轨模型，不冒称 OTIO 或所有编辑器通用的工程文件。

宿主将 Twick 或其他编辑器映射到统一项目；UI 与 Agent 都向同一服务、同一数据库提交命令。插件不嵌入编辑器 JSON、前端包、HTTP/WebSocket 服务、凭据、媒体下载或模型客户端。`actor` 是来源描述标签，不是认证身份；权限与可信身份记录由宿主负责。

| 宿主入口 | 返回与副作用 |
| --- | --- |
| `editing_protocol()` | 新的 JSON 兼容结构，包含 schema 和约定，无 I/O |
| `project_editing_plugin(service)` | 显式 runtime 插件，接收 `ProjectEditingPort`；不取得或关闭资源所有权 |
| `store.edit(EditCommand(...))` | `EditReceipt`；原子追加一个项目版本和一条命令回执，失败不写入 |
| `store.edit_state(project_id)` | `EditState`：一致读取当前 `Revision` 及下一步可撤销/重做的原始命令 ID，不存在目标时为 `None` |
| `store.edit_history(project_id, after_revision=0, limit=100)` | 按版本排序的回执 tuple，版本严格大于游标；limit 为 1–1000，空 tuple 表示没有下一页 |

### 提交、撤销与恢复

- 初次使用 `save(project, 0)` 创建项目；其后的人机协作修改统一走 `edit`。命令包含非空的项目/命令 ID、actor、严格正整数 `expected_revision` 和 action。apply 必须带非空 patch，不带目标；undo/redo 必须带 `target_command_id`，不带 patch。
- 补丁按顺序作用于独立文档，最终整体校验一次，再提交。因此可以在一次命令内添加素材、轨道和引用该素材的片段。ID、引用、时间范围、字段约束及项目身份必须有效；无实际变化的命令拒绝。中间不完整文档不会对外可见。保持锁定的轨道禁止增删、移动或修改片段；须先解锁，也可在同一批次显式解锁后修改。删除锁定轨道需要先单独提交解锁。
- 项目版本与回执在同一个 SQLite 事务提交。旧版本或 test 失败抛 `StateConflictError`；调用者应刷新状态，再明确构造新命令。非法补丁、模型或输入抛 `ValueError`，其中包括 Pydantic `ValidationError`；项目不存在抛 `NotFoundError`；数据库错误原样传播。不自动重试或合并。
- 命令 ID 在单个项目内唯一。相同 ID 和规范化后的相同请求重放时返回原始回执，不重复写入，后续修改或重启后仍成立；同 ID 不同请求抛 `StateConflictError`。重放回执不是最新状态，应调用 `edit_state` 重新同步。
- 每个 apply 批次是一个共享撤销单元。undo/redo 必须指向 `edit_state` 返回的目标；这是线性历史，不是选择性撤销或 CRDT。Agent 修改之后若有人工作业，需要先撤销后来的人工步骤，再撤销 Agent 步骤。新 apply 清空 redo；undo/redo 追加版本，不删除历史；目标始终使用原 apply 命令 ID。重放已验证历史步骤也会恢复对应的锁状态，同一步骤创建的锁不会阻止该步骤撤销。
- 绕过该协议的完整 save、分镜工具和 restore 构成历史边界：此前回执仍能读取，但不能跨越边界撤销。不会静默覆盖期间的修改。原项目 API 继续保持其已有语义。
- 回执包含实际规范化后的正向 patch、inverse、前后版本、命令 ID、actor 和 action。UI 仅在本地版本等于 base_revision 时应用回执，否则重新读取状态。`edit_history` 不包含普通项目保存，不能单靠它推导所有项目历史；分页游标使用末条回执 revision，并读取状态检查版本缺口。
- 编辑提交为同步操作，事务内部没有取消点。执行前取消不写入，提交后取消保留回执。响应丢失后重发同 ID、同内容，再同步状态。撤销只恢复项目引用，不删除原媒体、处理结果或已生成素材，不退还供应商费用。宿主负责固定历史素材，并在消费者和 host 关闭后关闭存储。

### 时间线与编辑器映射

时间单位为秒：`start` 表示项目时间线位置，`source_start` 表示源文件起点，`duration` 表示播放时长；视频/音频实际消耗的源时长为 `duration * speed`。真实源区间和哈希在制作时校验。视觉轨道 `order` 决定叠放顺序；片段通过稳定的 `track_id` 和素材 `source` ID 引用对象，文件路径保存在素材记录中。画面位置用像素，opacity 为 0–1，volume 为 0–2，0 表示静音。选区、缩放、拖拽临时状态和认证身份不写入项目；输出帧率与分辨率仍属于显式制作参数。

JSON Pointer 使用数组下标，不把 ID 当数组地址。宿主须根据 expected_revision 对应的快照解析下标，可先 test 对象 ID；批次内的插入/删除会改变后续下标。适配层转换编辑器实际采用的单位和 ID，对不支持的编辑器功能明确报错，不能丢弃后继续保存。空项目使用 `edit_timeline: null`；非空时间线仍要求正时长和至少一条轨道、一个片段。

例如“取素材第 5–12 秒、静音、放到 V2 的第 20 秒”，提交一个视频片段：`source_start: 5`、`duration: 7`、`speed: 1`、`volume: 0`、`start: 20`、`track_id: "V2"`，source 使用已有素材 ID。必要时在同批次新增轨道，并把时间线时长设为至少 27 秒。这一步保存剪辑决定；随后调用媒体处理/制作能力才生成实际文件。

### 宿主装配与验证

安装 `pip install 'axc-agent-engine[video-editing]'`。编辑执行和状态读取需要可选 JSON Patch 依赖；普通项目接口导入及现有保存/读取不依赖它。宿主构造一个 `SQLiteProjectStore`，同时挂载 `project_plugin(store)` 和 `project_editing_plugin(store)`，通过 `host.capabilities.require(EDITING)` 取得编辑服务。无需媒体文件的完整可执行例子见[英文装配示例](README.md#host-composition)。

Agent 还需注册并启用 [VideoEditingPlugin](../video_editing/README.zh-CN.md)；UI 经宿主自有通信层调用同一个服务。自定义持久化实现 `ProjectEditingPort` 的三个方法，保持相同原子性、回执和历史语义。原 `ProjectPort` 与 `video.projects.v1` 不变；新增服务不会要求既有自定义项目 provider 自动增加方法。SQLite 实现在现有数据库新增回执表，保留原项目版本。

验证入口：[协议案例](../../../../tests/video_workstation/test_editing_protocol.py)、[公开 Agent/宿主/渲染/重启/取消全链路](../../../../tests/video_workstation/test_editing_host.py)。Twick 浏览器联调和真实模型剪辑质量需由宿主另行验收，本次测试不代表这些能力已验收。
