# sessions

[English](README.md)

## 用途

在配置边界内查询和操作宿主持有的 Agent 会话。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, SessionsPlugin

registry = PluginRegistry()
registry.register_plugin(SessionsPlugin)
```

```yaml
plugins:
  sessions:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `allow_create` | `true` | 是否允许新建会话。 |
| `allow_operate` | `true` | 是否允许发消息和停止运行；关闭时只能读取。 |
| `cross_agent` | `true` | 是否允许访问其他 Agent 的会话。 |
| `max_depth` | `3` | 会话之间派活的最大嵌套层数。 |
| `max_active` | `16` | 一个会话同时派给多少个会话运行；由宿主原子校验。 |
| `wait_timeout` | `30` | session_wait 默认及最长等待秒数。 |
| `read_limit` | `50` | session_read 单次最多读取的消息条数。 |
| `read_max_chars` | `20000` | session_read 单次返回的最大字符数。 |
| `max_wakeups` | `100` | 发起方因完成通知自动唤醒的最大次数；0 表示不限制。 |

`max_wakeups` 是经校验的宿主通知策略参数。宿主从 Agent 配置读取后传给 `decide_notice_delivery`；此插件不投递通知，也不维护第二份唤醒计数。

## 工具与依赖

声明工具：`session_list`, `session_read`, `session_send`, `session_stop`, `session_create`, `session_watch`, `session_wait`

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。插件声明必需资源 `sessions.service`；未挂载就启用会在初始化时失败，服务仍由宿主持有，并在所有消费者退出后关闭。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主公开接口

会话服务契约和通知辅助函数统一从 `axc_agent_engine.plugins.general.coordination.sessions.host` 导入。
包根仅导出行为插件，不重复导出这些宿主接口。

```python
from axc_agent_engine.plugins.general.coordination.sessions.host import (
	SessionCaller,
	SessionInfo,
	SessionMessage,
	SessionService,
	build_notice_id,
	decide_notice_delivery,
	format_completion_notice,
)

agent = await template.instantiate(models=models, mounts={"sessions.service": service})
message_id = build_notice_id("target-session", "target-run")
text = format_completion_notice(title="审查", agent_name="reviewer", status="done", last_reply="已审查")
action = decide_notice_delivery(caller_state="idle", auto_wakeups=0, max_wakeups=100)
```

宿主实现 `SessionService`，负责权限校验和持久化写入。其方法全部为异步；插件借用服务，不拥有或关闭它。
`SessionInfo`、`SessionMessage` 是不可变记录；`SessionCaller.to_dict()` 返回新的调用方字典，并浅复制 provenance。

| 服务方法 | 返回与宿主职责 |
| --- | --- |
| `list_sessions(caller, filters)` | `list[SessionInfo]`；列出可访问会话，不启动运行 |
| `read(caller, session_id, since, limit)` | `list[SessionMessage]`；读取可选游标之后的已提交消息 |
| `send(caller, session_id, text, max_active)` | 含 `accepted` 及消息 ID/原因的字典；追加输入并启动或引导运行 |
| `create(caller, agent_name, text, title, max_active)` | 含 `accepted` 及会话 ID/原因的字典；创建会话并启动首轮 |
| `stop(caller, session_id)` | 含 `stopped`、`status` 的字典；停止当前运行，不删除历史 |
| `watch(caller, session_id, enabled)` | `None`；保存或移除完成通知订阅 |
| `authorize(caller, session_id, level, cross_agent)` | `granted`、`denied` 或 `unavailable`；执行宿主权限规则 |

协议本身不包装宿主异常，也不提供替代存储。会话工具转换其已约定的参数/授权失败；其他宿主实现错误通过执行链传播。

| 通知辅助函数 | 返回、异常与副作用 |
| --- | --- |
| `build_notice_id(target_session_id, target_run_id)` | 稳定 `str`；非字符串/空白 ID 抛 `ValueError`；不读写存储或投递 |
| `format_completion_notice(*, title, agent_name, status, last_reply, max_chars=4000)` | 三行文本 `str`；文本类型错误抛 `TypeError`，未知状态或负数/非整数上限抛 `ValueError`；只截断回复，零表示不保留回复字符 |
| `decide_notice_delivery(*, caller_state, auto_wakeups, max_wakeups)` | `start`、`inject`、`hold` 或 `drop`；非法状态、负数或非整数计数抛 `ValueError`；零上限表示不限；纯函数不实际启动运行 |

`NOTICE_STATUSES`、`CALLER_STATES` 列出合法输入，用于宿主校验和 UI 状态映射。
ID 对会话和运行两段分别进行百分号编码，冒号、百分号和 Unicode 不会导致跨段碰撞。
宿主自行持久化、投递通知，并用稳定 ID 去重。唤醒计数和权限要求见[会话操作](../../../../../docs/SESSIONS.md)。
回归入口：`tests/acceptance/test_graph_sessions_host.py`、`tests/plugins/test_sessions_notices.py`。

省略 `session_read.limit` 时，默认取 20 与 `read_limit` 中的较小值；显式提供的越界值仍会被拒绝。
