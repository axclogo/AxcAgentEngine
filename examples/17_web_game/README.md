# 网页游戏制作最小闭环

示例游戏只有点击计分，用于验证源码快照、固定版本检出、静态服务、真实浏览器点击、独立玩家状态、截图/录屏、源码 ZIP 和交付目录。通过公开插件宿主接口组合；没有模型、网络托管或发布费用。

安装 `pip install 'axc-agent-engine[interaction]'`，运行 `python -m playwright install chromium` 安装浏览器及录屏资源。明确传入该浏览器的可执行文件，以及一个尚不存在的独占工作区：

```bash
python -m examples.17_web_game.run --workspace /absolute/new-web-game --browser /absolute/chromium --port 8765
```

库入口为 `await main(root, browser, port)`，浏览器由调用者创建并关闭；CLI 自己创建隔离浏览器并在退出时关闭。正常或失败退出都会关闭预览和浏览器上下文；不会关闭库调用者注入的浏览器。端口冲突、浏览器/录屏依赖缺失、断言失败直接报错。

输出 `result.json`、`source.zip`、`sources/` 中的源码版本、`evidence/` 中的截图/录屏，以及 `releases/` 中的固定交付文件。只准备本地交付，不调用 publish。检查通过只代表固定交互规则成立；完整任务 accepted 需接入已有任务验收器，见[游戏工作台](../../axc_agent_engine/plugins/game/game_studio/README.zh-CN.md)。真实资源回归见 `tests/game_studio/test_examples.py`。
