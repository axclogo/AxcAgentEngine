# 交互测试

`interaction_plugin(driver, root, max_sessions=2)` 提供 `INTERACTION`。`PlaywrightDriver(browser, allowed_origins=(...))` 在宿主持有的浏览器上创建隔离上下文，Playwright 为宿主选装资源，默认引擎不导入。open/inspect/act/act_together/capture/end 均可纯代码调用。动作包含语义定位、坐标、填写、按键、触摸、尺寸及显式 `globalThis.__axcPlaytest` 桥（snapshot/reset/step/setSeed）；缺少桥直接失败，不编造游戏状态。默认 640×360、60 秒会话、最多 2 会话；按键等待最多 5 秒。录屏在打开时选择、关闭时完成，宿主需安装 Playwright 的 FFmpeg 资源。`test(TestPlan)` 执行固定断言并留存截图，evidence 重核截图哈希。source_digest 是调用方声明的标识，不能独立证明 URL 正在运行该版本。配置或工具异常直接抛出，质量不符记录 false；截图本身不证明视觉质量。关闭宿主仅清理上下文，不关闭外部浏览器。初始 URL 白名单不是网络沙箱，宿主隔离不可信应用。

包标识、注册入口与接口依赖以 [manifest.json](manifest.json). 不修改默认组合或 Agent YAML。宿主公开导出见 [host.py](host.py).

完整装配与可执行示例： [Game Studio](../../../game/game_studio/README.zh-CN.md). 回归及公开宿主验收： `tests/game_studio/`.

`active()` 列出活跃会话 ID；其他测试后端可注入 `InteractionDriver`。

会话关闭不等待操作锁，使驱动能终止阻塞的浏览器求值。并发 end 共用一次关闭；取消关闭等待者不会放弃资源释放。驱动关闭时必须终止自己会话内的操作。本地浏览器停止验收要求五秒内释放 context，并保持宿主 browser 连接。
