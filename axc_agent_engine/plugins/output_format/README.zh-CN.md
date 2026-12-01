# output_format

[English](README.md)

## 用途

校验结构化输出，并执行显式配置的修复尝试。

## 注册与配置

```python
from axc_agent_engine.plugins.output_format.plugin import OutputFormatPlugin

registry.register(OutputFormatPlugin)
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

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

行为入口要求基础辅助模型服务 `runtime.auxiliary_model`（`AUXILIARY_MODEL`），当前仅使用本地数据的配置也适用。宿主必须先挂载模型服务提供者再注册该插件；清单不选择模型或提供者。
