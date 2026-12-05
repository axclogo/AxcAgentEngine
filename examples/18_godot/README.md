# Godot 原生制作最小闭环

宿主提供 Godot 4.5+ 编辑器，示例不下载或选择引擎。将自带最小游戏复制到新工作区，真实导入、保存包含生成 UID 的源码版本、发送输入并核对 score、导出 PCK，最后启动和停止游戏。

```bash
python -m examples.18_godot.run --workspace /absolute/new-godot-game --godot /absolute/Godot --rendered
```

`--rendered` 需要可用显示环境并保存真实 PNG；省略时无头执行，不伪造截图。Linux 显示运行需要桌面或 Xvfb；本项目 CI 不启动 Godot。建议使用独立 self-contained Godot，避免共享用户数据与编辑器设置。工作区必须不存在，失败时保留证据，不清空旧数据。

库入口为 `await main(root, executable, rendered=False)`。输出包含 `result.json`、固定源码版本、原生断言和截图、`build/game.pck`、运行/停止记录。PCK 是资源包，需要 Godot 运行；它不是桌面安装包或 Web 发布包。平台 debug/release 导出还需宿主提供模板、SDK 和签名。插件所有权及失败约定见 [Godot](../../axc_agent_engine/plugins/game/godot/README.zh-CN.md)，真实资源回归见 `tests/game_studio/test_examples.py`。
