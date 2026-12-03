# 人机协作视频编辑工具

这个可选行为插件让 Agent 与人工编辑器修改同一份项目，侧重编辑命令、版本冲突和共享撤销/重做；`media_processing` 负责实际文件处理与渲染。宿主把 Twick 或其他编辑器适配到统一协议，本插件不内置前端或编辑器依赖。

身份、依赖方向和版本由 [manifest.json](manifest.json) 声明。行为需要 `video.project_editing.v1`，不提供服务，也不自动启用。公开跨插件契约和唯一协议说明位于 [video_project](../video_project/README.zh-CN.md#编辑器无关的编辑协议)。项目服务负责事务语义；数据库、鉴权、媒体文件和通信层归宿主所有。

从 [host.py](host.py) 导入 `VideoEditingPlugin`，注册到 `PluginRegistry`，并设置 `plugins.video_editing: {enabled: true}`。YAML 只接受 `enabled`；宿主通过项目插件入口装配 `project_editing_plugin(store)`。SQLite 实现需要安装 `pip install 'axc-agent-engine[video-editing]'`。缺失服务或依赖直接报错。

工具：`video_editing_protocol` 返回协议结构和约定；`video_editing_state` 返回当前项目版本及可撤销/重做的命令 ID；`video_editing_history` 分页读取已提交回执；`video_editing_apply` 原子提交批量编辑或执行撤销/重做。读取需要 `video_project_read`，写入需要 `video_project_write`；启用插件不等于授予能力。非法补丁、引用错误、轨道锁定、版本过期及命令 ID 冲突均直接失败，不留下部分修改。actor 仅是描述标签，不是鉴权凭证。

行为插件不创建或关闭模型客户端、调度器、外部编辑器、媒体进程和数据库；服务借用随 Agent 作用域释放。文件处理与生成独立执行：撤销恢复项目引用，不删除生成文件或退还供应商费用。提交后取消仍保留回执，应读取状态后显式撤销。[公开宿主验收](../../../../tests/video_workstation/test_editing_host.py) 覆盖装配、实际渲染、取消和重启；确定性模型不代表真实模型剪辑质量，也不代表 Twick 已完成联调。
