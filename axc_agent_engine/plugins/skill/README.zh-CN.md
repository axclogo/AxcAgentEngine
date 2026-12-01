# skill

[English](README.md)

## 用途

从挂载目录或路径发现技能，并执行被允许的技能脚本。

## 注册与配置

```python
from axc_agent_engine.plugins.skill.plugin import SkillPlugin

registry.register(SkillPlugin)
```

```yaml
plugins:
  skill:
    enabled: true
```

先在宿主插件注册表注册插件类，再在 Agent YAML 中启用。运行期资源归宿主持有并显式注入，YAML 仅声明配置值。

## 配置参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `paths` | `[]` | 技能目录路径列表。 |
| `allowed_skills` | `[]` | 允许加载的技能名列表；为空表示不限制。 |
| `denied_skills` | `[]` | 禁止加载的技能名列表。 |
| `allow_scripts` | `true` | 是否允许运行技能脚本。 |
| `allowed_script_names` | `[]` | 允许执行的脚本相对路径列表。 |
| `allowed_extensions` | `[".py", ".sh"]` | 允许执行的脚本扩展名。 |
| `duplicate_policy` | `"error"` | 遇到重复技能名时的处理策略。 |
| `timeout` | `60` | 脚本执行超时秒数。 |
| `max_skill_content_chars` | `100000` | 单个技能说明内容最大字符数。 |
| `max_result_bytes` | `256000` | 超过该字节数的脚本结果会尝试外部化。 |

## 工具与依赖

声明工具：`list_skills`, `load_skill`, `skill_status`, `reload_skills`, `run_skill_script`

声明的插件依赖：`depends_on` 未声明；资源要求由初始化或使用入口校验。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。
