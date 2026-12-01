# builtin_tools

[中文](README.zh-CN.md)

## Purpose

Expose selected file, command, HTTP and artifact tools with capability checks.

## Registration and configuration

```python
from axc_agent_engine.plugins.builtin_tools.plugin import BuiltinToolsPlugin

registry.register(BuiltinToolsPlugin)
```

```yaml
plugins:
  builtin_tools:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `diff_max_bytes` | `204800` | diff_max_bytes |
| `load` | `[]` | Load tools |
| `defer` | `[]` | Deferred tools |

## Tools and dependencies

Declared tools: `tool_search`, `get_time`, `file_read`, `file_list`, `file_grep`, `file_glob`, `file_tree`, `file_info`, `file_write`, `file_append`, `file_edit`, `http_request`, `python_exec`, `shell`, `pip_install`, `artifact_read`, `artifact_search`, `artifact_page`

Declared service dependency: `SHELL_RISK_CLASSIFIER`, validated by the kernel through `required_services`. Command executors are host resources checked before use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

Command tools (`shell`, `python_exec`, `pip_install`, `file_grep`) require a host-injected `CommandExecutor`. Missing or malformed resources fail before execution; this plugin never constructs a local executor. The host chooses local, container, or remote execution. Shell classification requires the declared `SHELL_RISK_CLASSIFIER` service in the execution scope; the official bundle explicitly selects the risk provider. Python uses the explicit executor through the public sandbox adapter, including false-valued custom executors.

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
