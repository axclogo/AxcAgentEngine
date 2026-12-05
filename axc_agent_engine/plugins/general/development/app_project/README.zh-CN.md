# 应用项目版本

`project_plugin(store)` 提供 `PROJECTS`。宿主注入并持有 `SQLiteSourceStore(root)`。`commit(CommitRequest)` 按显式文件清单保存源码、设计文本、引擎标识和媒体素材 ID。预期版本 0 创建项目，后续提交必须匹配当前版本。`read/history/diff/checkout/archive/unpack` 操作固定版本；检出与解包仅写入新目录。ZIP 检查文件哈希、重复项、路径越界与容量。源码目录不得包含版本仓库；清单外文件不交付。素材 ID 复用 media_assets，宿主负责引用保留；本插件不生成素材、不自动 pin。宿主关闭引擎后关闭 store。

包标识、注册入口与接口依赖以 [manifest.json](manifest.json). 不修改默认组合或 Agent YAML。宿主公开导出见 [host.py](host.py).

完整装配与可执行示例： [Game Studio](../../../game/game_studio/README.zh-CN.md). 回归及公开宿主验收： `tests/game_studio/`.

`list_projects` 供代码与 UI 调用方发现记录；游标分页按 ID 排序。

blob 写入失败会清理暂存文件，不创建源码版本；原始存储错误继续抛出，宿主恢复存储后可重新提交。
