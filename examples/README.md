# 可执行学习示例

先完成 [30 行快速开始](../docs/GETTING_STARTED.md)，再按下面的学习顺序阅读。目录编号保留已有示例定位；学习顺序按概念安排。
普通宿主只从 `axc_agent_engine.host` 导入；05、08、11 中实现插件的文件另用公开插件开发契约，06、07 使用独立 sidecar 应用的公开包。

安装 `python -m pip install -e ".[dev,api]"`。01–15 中除离线 09 外，直接运行需要明确配置 `AXC_LLM_BASE_URL`、`AXC_LLM_API_KEY`、`AXC_LLM_MODEL`；三个值都必填，没有默认凭据。下列命令均从仓库根目录运行。

| 顺序 | 示例 | 本例新增 | 命令 |
| --- | --- | --- | --- |
| 1 | [最小对话](01_basic_chat/README.md) | 创建 Host、注册 ReAct、异步加载 Agent，然后取得一次完整文本回答。 | `python -m examples.01_basic_chat.run` |
| 2 | [调用一个工具](02_tool_agent/README.md) | 在对话基础上只增加 get_time 工具，观察模型请求和真实工具结果。 | `python -m examples.02_tool_agent.run` |
| 3 | [人工审批与提问](12_approval/README.md) | 用一个 InteractionChannel 配对请求和回复，运行在等待期间暂停。示例固定批准并回复中文，仅供演示；生产 UI 应让用户决定。 | `python -m examples.12_approval.run` |
| 4 | [长期记忆](13_memory/README.md) | 给身份范围提供 KV 存储；删除会话历史后，用同一身份召回长期记忆。 | `python -m examples.13_memory.run` |
| 5 | [上下文压缩](14_compaction/README.md) | 显式生成摘要，并读取保存的 CompactionState；摘要不删除外部长期记忆。 | `python -m examples.14_compaction.run` |
| 6 | [检索已有资料](03_rag_agent/README.md) | 增加本地知识检索；只读本目录 docs 中的演示资料。 | `python -m examples.03_rag_agent.run` |
| 7 | [流式事件](04_streaming/README.md) | 用 stream_run 逐条消费事件，检查 DONE，而不是把迭代结束误认为成功。 | `python -m examples.04_streaming.run` |
| 8 | [独立任务验收](10_task_runtime/README.md) | 通过 host.tasks 提交并执行持久任务；模型用 submit_task_result 给候选，验收器独立比较整数 5。 | `python -m examples.10_task_runtime.run` |
| 9 | [按任务交接协作](06_multi_agent/README.md) | 每次发言对应独立任务契约；群聊按顺序推进，主管模式使用结构化分派指令。格式验收不证明工程交付正确。 | `python -m examples.06_multi_agent.run_group_chat` |
| 10 | [协作调度方式](07_simulation/README.md) | 在已知任务协作模型上替换辩论/红蓝调度；不增加权限或真实攻防工具。 | `python -m examples.07_simulation.run_debate` |
| 11 | [隔离工作区和补丁证据](15_workspace/README.md) | 在临时 Git worktree 中执行 file_write；独立验收器读取导出的不可变补丁，源 checkout 不变，显式释放工作树。 | `python -m examples.15_workspace.run` |
| 12 | [在途运行控制](09_live_input/README.md) | 默认模式演示插话；--cancel 演示停止与未处理消息；--fork 演示从历史切点分支。每次只运行一种模式。 | `python -m examples.09_live_input.run` |
| 13 | [未知写入效果核对](11_task_reconciliation/README.md) | 向临时 SQLite 账本写入后注入断连；原错误保留，宿主启动 recover_tasks，让独立只读运行核对外部证据。不得重复写入。 | `python -m examples.11_task_reconciliation.run` |
| 14 | [行为插件开发](05_custom_plugin/README.md) | 用 manifest 注册 StatsPlugin，观察钩子和每次运行隔离的统计。插件实现使用开发层；run.py 只用宿主门面。 | `python -m examples.05_custom_plugin.run` |
| 15 | [策略插件开发](08_custom_loop/README.md) | 注册 SingleReplyPlugin 替换完整执行循环；同模板显式选择 single_reply 或 por。 | `python -m examples.08_custom_loop.run` |

## 媒体与游戏的独立宿主示例

以下示例使用本地真实处理器、浏览器或 Godot，不要求模型账号。按各自说明显式准备资源，输出和证据保留在指定工作区，不执行公网发布。

| 示例 | 真实流程 |
| --- | --- |
| [16 本地媒体](16_media/README.md) | 输入视频→剪辑→预览→技术审查→素材与工程归档 |
| [17 网页游戏](17_web_game/README.md) | 固定源码→本地预览→点击与状态断言→截图/录屏→交付目录 |
| [18 Godot](18_godot/README.md) | 工程导入→源码版本→原生试玩→资源包导出→运行和停止 |

## 自动运行边界

`python -m pytest tests/docs tests/engine/test_example_strategies.py -q --no-cov` 实际执行 01–15 学习示例。16–18 的实际运行资源与验收命令见[开发指南](../docs/CONTRIBUTING.md#媒体与游戏真实资源验收)。
快速开始通过真实回环 HTTP 服务调用 OpenAIClient；其他示例注入实现 LLMProvider 的受控模型，触发真实工具、交互、任务、工作树及恢复流程。
不 monkeypatch Host 或任务执行器，不导入 task_runtime/domain 伪装宿主调用。HTTP 测试需要允许本机回环端口；无需访问外网。

模型、数据库、命令执行器和凭据仍由应用提供。演示验收器只证明其明确检查的内容；群聊格式通过不等于业务方案正确，任务 accepted 也只针对绑定需求与验收规则。
