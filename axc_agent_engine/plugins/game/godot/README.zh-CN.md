# Godot 接入

`godot_plugin(executable, evidence_root)` 提供 `GODOT`，依赖 `app.runtime.v1`。宿主显式提供 Godot 4.5+ 编辑器可执行文件；缺失直接失败。inspect 读取真实 ProjectSettings、输入动作与导出预设；import_project 导入资源，退出码为 0 但出现 ERROR/SCRIPT ERROR 仍报错。run 可启动工程或指定场景、无头或渲染模式，最大 30 FPS、单线程场景。export 按 export_presets.cfg 预设执行 debug/release/pack，输出必须为源码外的新目录；导出模板、平台 SDK 和签名归宿主。test 支持逐帧等待、种子、动作/键盘/鼠标输入、节点属性相等断言、显式工程测试方法及截图。无头截图报错；渲染测试使用兼容渲染器和 640×360。源码外保留引擎版本、源码哈希、断言、日志、截图；测试中源码变化则证据无效。直接支持 GDScript 工程，C# 需宿主提供 .NET 编辑器与构建环境。不自动操作编辑器 GUI，不自动下载引擎。

包标识、注册入口与接口依赖以 [manifest.json](manifest.json). 不修改默认组合或 Agent YAML。宿主公开导出见 [host.py](host.py).

完整装配与可执行示例： [Game Studio](../game_studio/README.zh-CN.md). 回归及公开宿主验收： `tests/game_studio/`.

先导入工程，再把生成的 UID 等源码文件一并保存到固定版本。截图保留独立哈希，`evidence` 重新校验；大日志通过 stdout_path/stderr_path 保留引用。`godot_verifier`/`GODOT_RULE_SCHEMA` 的接入方式见游戏工作台文档。

[Godot 示例](../../../../examples/18_godot/README.md)
