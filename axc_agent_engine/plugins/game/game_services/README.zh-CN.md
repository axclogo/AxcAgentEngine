# 游戏数据服务

`game_data_plugin(store)` 提供 `GAME_DATA`，使用宿主持有的 `SQLiteGameData(path)`。`Player(game, subject)` 必须来自宿主已认证的身份，不能直接信任客户端传入的玩家 ID；不内置登录供应商、HTTP 监听或凭据。房间支持人数限制、离开后房主转移、房主按版本更新共享状态、游标事件与闭房。存档按游戏/玩家/槽隔离并校验预期版本；排行榜保留最高有限分数、同分稳定排序。单条数据最多 64 KiB，事件每页最多 100 条。宿主负责分数验证、配额与清理、鉴权及 HTTP/WebSocket 传输。本能力是持久房间协调，不是权威实时物理服务器。没有允许 Agent 冒充玩家的工具；宿主在引擎消费者关闭后关闭存储。

包标识、注册入口与接口依赖以 [manifest.json](manifest.json). 不修改默认组合或 Agent YAML。宿主公开导出见 [host.py](host.py).

完整装配与可执行示例： [Game Studio](../game_studio/README.zh-CN.md). 回归及公开宿主验收： `tests/game_studio/`.
