# skill

[中文](README.zh-CN.md)


Script execution requires a host executor through `HostServices(command_executor=...)`; missing executors raise `MissingServiceError` without creating a local process executor. The host owns injected executors and audit/artifact stores; the plugin does not close them.

## Purpose

Discover skills from mounted catalogs or paths and execute permitted scripts.

## Registration and configuration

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

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `paths` | `[]` | Paths |
| `allowed_skills` | `[]` | Allowed skills |
| `denied_skills` | `[]` | Denied skills |
| `allow_scripts` | `true` | Allow scripts |
| `allowed_script_names` | `[]` | Allowed script names |
| `allowed_extensions` | `[".py", ".sh"]` | Allowed extensions |
| `duplicate_policy` | `"error"` | Duplicate policy |
| `timeout` | `60` | Timeout |
| `max_skill_content_chars` | `100000` | Max skill content chars |
| `max_result_bytes` | `256000` | Max result bytes |

## Tools and dependencies

Declared tools: `list_skills`, `load_skill`, `skill_status`, `reload_skills`, `run_skill_script`

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host-owned catalogs

`axc_agent_engine.plugins.general.integration.skill.host` exports only `SkillDefinition` and `SkillCatalog`. Register `SkillPlugin` through the main host facade. `SkillDefinition` is a typed dictionary: `name` identifies the skill; `content` (or `body`) contains its instructions. Optional metadata includes description, version, when_to_use, trigger_keywords, author, source, trusted and content_hash; `skill_dir`, `skill_md` and `scripts_path` identify local files.

```python
from axc_agent_engine.plugins.general.integration.skill.host import SkillCatalog, SkillDefinition


class Catalog:
	def list_skills(self) -> list[SkillDefinition]:
		return [SkillDefinition(name="review", content="Check the evidence before accepting a result.")]


catalog: SkillCatalog = Catalog()
agent = await template.instantiate(models=models, mounts={"skill.catalog": catalog})
```

`list_skills()` is synchronous and returns an iterable of definitions. The plugin reads it at initialization and reload; a list of definitions can also be mounted directly. Empty/invalid catalogs fail initialization. The host owns the catalog; unloading an Agent does not close it. Script execution still requires the explicitly injected `CommandExecutor` and configured permissions. Script policy, runner, presenter and resolved-script records are internal, not host extension points.

Script nonzero exit codes and timeouts set ToolOutput.is_error while retaining output and artifact references. max_skill_content_chars counts characters; content exceeding this threshold is externalized when the host provides artifact storage.
