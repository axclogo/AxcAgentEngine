# tracing

[English](README.md)

## 用途

按配置采集、采样、脱敏执行 span，并通过配置的接收端导出。

## 注册与配置

```python
from axc_agent_engine.plugins.tracing.plugin import TracingPlugin

registry.register(TracingPlugin)
```

```yaml
plugins:
  tracing:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `output` | `"log"` | trace 输出目标。 |
| `include_arguments` | `false` | span 中是否记录工具参数。 |
| `include_result` | `false` | span 中是否记录工具结果。 |
| `sample_rate` | `1.0` | trace 采样率，范围 0 到 1。 |
| `sample_errors` | `true` | 是否强制采样错误 span。 |
| `slow_span_ms` | `0` | 达到该耗时毫秒数的 span 会被采样，0 表示关闭。 |
| `recent_limit` | `200` | 内存中保留的最近 span 数。 |
| `queue_limit` | `1000` | 异步导出队列上限。 |
| `redact_keys` | `[]` | 额外脱敏字段名；会与内置敏感键合并。 |
| `audit_mode` | `false` | 是否以审计模式记录 trace。 |

## 工具与依赖

声明工具：`trace_status`, `get_trace`, `list_traces`

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。
