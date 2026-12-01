# sessions

[English](README.md)

## 用途

在配置边界内查询和操作宿主持有的 Agent 会话。

## 注册与配置

```python
from axc_agent_engine.plugins.sessions.plugin import SessionsPlugin

registry.register(SessionsPlugin)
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

## 工具与依赖

声明工具：`session_list`, `session_read`, `session_send`, `session_stop`, `session_create`, `session_watch`, `session_wait`

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。
