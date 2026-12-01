# skill

[中文](README.zh-CN.md)

## Purpose

Discover skills from mounted catalogs or paths and execute permitted scripts.

## Registration and configuration

```python
from axc_agent_engine.plugins.skill.plugin import SkillPlugin

registry.register(SkillPlugin)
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

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
