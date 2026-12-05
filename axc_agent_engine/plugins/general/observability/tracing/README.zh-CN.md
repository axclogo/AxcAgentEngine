# tracing

[English](README.md)

## 用途

按配置采集、采样、脱敏执行 span，并通过配置的接收端导出。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, TracingPlugin

registry = PluginRegistry()
registry.register_plugin(TracingPlugin)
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

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主 API

从主门面注册 `TracingPlugin`；从 `axc_agent_engine.plugins.general.observability.tracing.host` 导入 `TraceExporter`，经 `instantiate(..., mounts={"tracing.exporter": exporter})` 注入。回调收到一条 span 字典，返回 `None` 或最终返回 `None` 的 coroutine。同步错误立即传播，异步工作被跟踪，并在关闭时等待完成、传播错误；队列满或无事件循环时调度抛 `RuntimeError`。先前导出可能已产生外部写入，不因后续失败回滚，也不关闭宿主的 exporter/store。持久化仍可使用主门面的 `HostServices.span_store`。

正常关闭会等待全部已启动导出结束再报告失败；若关闭等待被中断时已有导出错误，优先传播原错误并保留关闭中断为 context，该次失败不代表其他导出已结束。单个普通错误保留原异常，多错误或供应方自行取消的导出以保留原对象的 `BaseExceptionGroup` 报告。关闭等待者取消或插件关闭期限到达时，未完成导出仍被跟踪并由后续关闭重试等待，不会直接取消外部写入。已报告错误只消费一次，成功重试不重复上报。注入的 exporter 始终归宿主所有。

工具追踪终态使用行为钩子处理后的单次调用有效风险。执行失败或取消时，未完成的模型、工具 span 会先于根 span 以失败状态结束，不保留悬空追踪。同时启用 `safety.pii_masking` 时，工具结果观测发生在该文本策略之后。
