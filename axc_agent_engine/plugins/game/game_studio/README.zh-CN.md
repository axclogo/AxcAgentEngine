# 游戏工作台功能插件

本包把 OhMyGame 的制作工作方式接到现有 Agent 上：需求与设计、源码版本、素材复用、构建、运行、试玩、验收和交付均可用 Python 调用。WebUI 负责展示与管理，不属于这里。参考仓库固定为 [OhMyGame ae465347](https://github.com/WhiteTowerAI/ohmygame/tree/ae465347b11e4c15b2e4aefdcf9113cfd4dbaf9b)，本实现没有复制其应用代码。

## 能力与边界

| 插件 | 用途 | 纯代码服务 |
| --- | --- | --- |
| [app_project](../../general/development/app_project/README.zh-CN.md) | 设计文本、素材引用、不可变源码版本、比较、检出、ZIP | `PROJECTS` |
| [app_runtime](../../general/development/app_runtime/README.zh-CN.md) | 显式构建命令、静态/开发服务器、日志、停止与重启 | `RUNTIME` |
| [interaction_test](../../general/testing/interaction_test/README.zh-CN.md) | 隔离玩家、语义/坐标/键盘/触摸操作、截图、录屏、固定断言 | `INTERACTION` |
| [godot](../godot/README.zh-CN.md) | Godot 4.5+ 工程检查、导入、场景运行、导出、原生试玩 | `GODOT` |
| [game_services](../game_services/README.zh-CN.md) | 房间、事件、共享状态、玩家存档、排行榜 | `GAME_DATA` |
| [app_release](../../general/development/app_release/README.zh-CN.md) | 固定交付文件、发布意图、原作业查询、本地目录发布 | `RELEASES` |
| game_studio | 将上面制作接口声明成 Agent 工具 | `GameStudioPlugin` |

源码编辑和依赖安装复用 builtin_tools/CodeAct 及宿主命令执行器；设计文档可作为项目 design 保存。素材生成、批量作业、图库、图像/音频处理继续使用 media_generation、media_generation_batches、media_assets、media_processing、media_transforms 与 media_workflow。模型仍由宿主 AgentModels 选择，DeepSeek 等文本模型不自动获得图像、3D 或语音生成能力。生成外部作业仍遵守原媒体插件授权、预算、原 ID 查询契约。

不引入新推理循环。POR 规划，ReAct/CodeAct 执行，EO 用固定任务契约和独立验证器验收。`game_studio` 是可选行为组合，不是游戏对象模型或默认 bundle；单独剪裁、网页应用开发和浏览器测试可以只装需要的服务。

## 纯代码装配

以下片段放在宿主程序中。`root` 是 B 项目独占目录；`godot_executable` 是宿主提供的 Godot 4.5+ 编辑器；`browser` 是宿主创建并持有的 Playwright 浏览器。这里只装配服务，不会启动游戏或浏览器。

```python
from axc_agent_engine.host import create_host, WorkspaceCommandExecutor
from axc_agent_engine.plugins.general.development.app_project.host import SQLiteSourceStore, project_plugin
from axc_agent_engine.plugins.general.development.app_runtime.host import LocalProcessDriver, runtime_plugin
from axc_agent_engine.plugins.general.testing.interaction_test.host import PlaywrightDriver, interaction_plugin
from axc_agent_engine.plugins.game.godot.host import godot_plugin
from axc_agent_engine.plugins.game.game_services.host import SQLiteGameData, game_data_plugin
from axc_agent_engine.plugins.general.development.app_release.host import DirectoryPublisher, release_plugin

sources = SQLiteSourceStore(root / "sources")
players = SQLiteGameData(root / "players.db")
host = create_host(
	runtime_plugins=(
		project_plugin(sources),
		runtime_plugin(root / "processes", LocalProcessDriver(), WorkspaceCommandExecutor(str(root))),
		interaction_plugin(PlaywrightDriver(browser, allowed_origins=("http://127.0.0.1:8765",)), root / "tests"),
		godot_plugin(godot_executable, root / "godot-evidence"),
		game_data_plugin(players),
		release_plugin(root / "releases", DirectoryPublisher(root / "published")),
	)
)
# Run authorized operations explicitly. 仅显式调用已授权操作。
await host.close()
sources.close()
players.close()
# The external browser remains host-owned. 外部浏览器仍归宿主关闭。
```

不需要浏览器时不装 interaction_test；不需要 Agent 工具时不装 game_studio。runtime 只有 Godot 的必需依赖。外部进程运行不是沙箱；宿主负责运行授权、项目目录及平台进程隔离。POSIX 本地进程驱动是具体实现，Windows 需注入遵守 `ProcessDriver`/`ProcessHandle` 的进程树驱动。

## Godot 代码调用

```python
from axc_agent_engine.plugins.game.godot.host import GODOT, GodotTest, GodotStep

godot = host.capabilities.require(GODOT)
# These calls execute Godot; the host must authorize them. 以下调用执行 Godot，需宿主授权。
info = await godot.inspect(project_directory)
await godot.import_project(project_directory)
report = await godot.test(
	GodotTest(
		directory=project_directory,
		steps=(
			GodotStep(kind="action", name="ui_accept"),
			GodotStep(kind="assert", target=".", property="score", value=1),
		),
	)
)
```

项目需要对应 InputMap 动作、节点与属性；不存在是配置错误，不当作质量不通过。headless 默认开启，不能截图；渲染截图必须显式 `headless=False`。运行进程由 `RUNTIME.stop` 停止。导出指定 `GodotExport`、已有预设及新的输出目录；Web/桌面/手机导出取决于宿主安装的模板和平台 SDK，不伪造成功。

Godot 使用自身项目 `user://`、编辑器缓存及导出模板目录。宿主应为 B 项目使用独立的 Godot 运行环境（例如官方 self-contained 模式），避免和其他工程共享数据；插件不篡改全局环境、用户目录或项目配置。

## Agent 与验收

从 [host.py](host.py) 导入 `GameStudioPlugin`，与现有 ReAct/POR/EO 等注册到宿主 `PluginRegistry`。Agent YAML 启用 `game_studio`；工具权限分别为 `game_studio_safe`、`game_studio_moderate`、`game_studio_dangerous`，由宿主明确允许。具体工具及输入 schema 见 [tools.py](tools.py)。需要全套制作服务时才启用这个组合；模型不能自行启用发布授权。

Godot 的 `godot_verifier` 与 `GODOT_RULE_SCHEMA` 对契约指定的源码版本重新运行测试，校验候选、运行前后源码与断言；不是信任 Agent 提交的 passed。浏览器的 `interaction_verifier` 与 `INTERACTION_RULE_SCHEMA` 重新运行固定 TestPlan，宿主必须提供证明预览当前源码的 `current_source_digest()`。服务须借自宿主持有的子作用域，并保持到验证器结束。

固定版本失败后的修订创建新版本；验收目标变化须由宿主现有任务契约机制接续，不能由 Agent 改标准。质量断言为 false 才进入修正；缺资源、工具异常、源文件变化直接报错。候选提交成功不等于 accepted。截图和日志只是证据；视觉质量需要真实支持图像输入的审查器。

## 资源、依赖与验证

包及入口以 [manifest.json](manifest.json) 为准，硬插件依赖为空，服务依赖显式列出。插件不接管模型/凭据/浏览器/数据库资源所有权，不修改默认加载、旧接口、内核或全局文档。新增公共契约审计只增加对应模块白名单。

Python 依赖沿用本工程；Playwright 是浏览器宿主的可选依赖，录屏还需要其 FFmpeg 资源。Godot、导出模板、包管理器和平台 SDK 全由宿主提供。纯 Python 测试使用注入的测试端口，运行 `pytest tests/game_studio/test_sources.py tests/game_studio/test_offline.py tests/game_studio/test_data_release.py` 不启动应用。实际进程/浏览器/Godot 测试另在 test_runtime.py、test_interaction.py、test_godot.py，需要明确授权及对应环境变量。

真实 Godot、浏览器交互、录屏、平台导出和外部托管不能用离线测试代替验收。当前开发任务遵守用户禁止启动应用的要求，保留实际验收入口，不主动执行。宿主/其他插件评估事项见 [INTEGRATION_REVIEW.txt](INTEGRATION_REVIEW.txt)。
