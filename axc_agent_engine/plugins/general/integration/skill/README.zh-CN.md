# skill

[English](README.md)


脚本执行要求宿主通过 `HostServices(command_executor=...)` 注入执行器；缺失时抛 `MissingServiceError`，不会创建本地进程执行器。宿主拥有执行器和审计/产物存储，插件不会关闭它们。

## 用途

从挂载目录或路径发现技能，并执行被允许的技能脚本。

## 注册与配置

```python
from axc_agent_engine.host import PluginRegistry, SkillPlugin

registry = PluginRegistry()
registry.register_plugin(SkillPlugin)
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

清单的 `behavior` 入口未声明硬插件依赖；所需运行时接口以 [manifest.json](manifest.json) 为准，在 Agent 初始化前校验。宿主资源通过独立注入入口提供。

## 源码与验证

入口：[plugin.py](plugin.py). 配置 Schema 与公开声明是权威契约；可选功能可能需要额外宿主资源。参见[插件开发规范](../../../../../docs/PLUGIN_DEVELOPMENT.md)与[声明清单](../../../../../docs/PLUGIN_DECLARATIONS.md)。

## 清单与注册

[manifest.json](manifest.json) 是注册元数据来源，声明包标识、版本、职责说明，以及每个入口独立的服务与插件依赖。宿主显式选择入口，注册时先校验清单再初始化。清单不会自动安装依赖或创建宿主资源。

## 宿主持有的技能目录

`axc_agent_engine.plugins.general.integration.skill.host` 只公开 `SkillDefinition` 和 `SkillCatalog`；`SkillPlugin` 仍从主宿主门面注册。`SkillDefinition` 是有类型的字典：`name` 标识技能，`content`（或 `body`）存放说明。可选元数据为 description、version、when_to_use、trigger_keywords、author、source、trusted、content_hash；`skill_dir`、`skill_md`、`scripts_path` 指定本地文件位置。

```python
from axc_agent_engine.plugins.general.integration.skill.host import SkillCatalog, SkillDefinition


class Catalog:
	def list_skills(self) -> list[SkillDefinition]:
		return [SkillDefinition(name="review", content="Check the evidence before accepting a result.")]


catalog: SkillCatalog = Catalog()
agent = await template.instantiate(models=models, mounts={"skill.catalog": catalog})
```

`list_skills()` 同步返回技能定义的可迭代集合，插件在初始化和重载时读取；也可直接挂载定义列表。空目录或非法条目会使初始化失败。目录归宿主所有，Agent 卸载不关闭它。执行脚本仍要求显式注入 `CommandExecutor` 并授予权限。脚本策略、运行器、结果展示器和已解析脚本记录属于内部实现，不是宿主扩展点。

脚本退出码非零或超时时设置 ToolOutput.is_error，同时保留输出和产物引用。max_skill_content_chars 按字符计数；内容超过阈值且宿主提供产物存储时才外部化。
