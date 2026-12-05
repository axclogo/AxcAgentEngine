# output_format

[English](README.md)

## 用途

校验结构化输出，并执行显式配置的修复尝试。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, OutputFormatPlugin

registry = PluginRegistry()
registry.register_plugin(OutputFormatPlugin)
```

```yaml
plugins:
  output_format:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `type` | `""` | 输出格式类型。 |
| `schema` | `{}` | JSON Schema 或结构化输出契约。 |
| `template` | `""` | 输出模板文本。 |
| `constraints` | `""` | 输出必须满足的额外约束。 |
| `strict` | `false` | 是否严格执行输出校验。 |
| `auto_repair` | `true` | 校验失败时是否尝试自动修复。 |
| `repair_attempts` | `1` | 自动修复最大尝试次数。 |
| `repair_timeout` | `30` | 单次修复超时秒数。 |
| `max_output_chars` | `0` | 最终输出字符上限，0 表示不限制。 |
| `schema_id` | `""` | Schema 标识。 |
| `schema_version` | `""` | Schema 版本。 |

## 工具与依赖

声明工具：`output_format_validate`

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须在 Agent 行为初始化前挂载模型服务提供者；清单不选择模型或提供者。

## 校验与失败边界

`jsonschema` 是必装依赖；插件使用完整 JSON Schema 校验，不提供依赖缺失时的手写降级模式。`type: json_schema` 的 schema 在实例初始化时检查，非法配置抛 `SchemaError`，不会调用主模型或修复模型；未知 `$schema` 方言也明确拒绝。有效 schema 下的输出错误仍按 `strict`、`auto_repair` 和 `repair_attempts` 处理。`NaN`、`Infinity`、`-Infinity` 属于 JSON 解析错误，可以按显式配置修复；这项检查只针对上述字面量，不以浮点数范围作为 JSON 语法规则。

校验器不会下载外部 `$ref`。本地 `$defs` 引用可用；引用无法解析时抛 `SchemaError`，不会当成输出问题发起修复。校验结果和审计 metadata 不再包含 `degraded` 字段。

修复模型自身的异常（包括 `TimeoutError`）和取消清理异常原样传播，不转换为输出不合格或继续修复。只有本插件的 `repair_timeout` 到期才抛 `ExecutionTimeoutError`；供应方吞掉到期取消并返回结果，也不能把已超时修复报成成功。修复正常返回但内容不合格时，仍按配置的次数重试。

## 宿主 API

从主门面注册 `OutputFormatPlugin`，从 `axc_agent_engine.plugins.general.output.output_format.host` 导入 `OutputContractError`。严格最终输出校验在校验/允许的修复无法满足契约时抛该 `PluginError` 子类，`errors` 列出违规，`envelope` 提供结构化契约错误；不会撤销已经完成的工具副作用。也可用 errors/details 构造异常，不产生 I/O。配置中的非法 JSON Schema 在初始化时抛 `SchemaError`，修复模型错误传播。校验/修复内部辅助与提示词不属于独立宿主服务。

`constraints` 是用于 text 输出的字符串，最终文本必须包含该原文。Markdown 校验从 `template` 提取的标题；JSON 使用 `schema`。未知格式名称在配置校验时失败，`constraints` 不接受对象式规则。
