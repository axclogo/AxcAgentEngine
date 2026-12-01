# sessions

[中文](README.zh-CN.md)

## Purpose

Expose bounded inspection and operation of host-owned Agent sessions.

## Registration and configuration

```python
from axc_agent_engine.plugins.sessions.plugin import SessionsPlugin

registry.register(SessionsPlugin)
```

```yaml
plugins:
  sessions:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `allow_create` | `true` | Allow create |
| `allow_operate` | `true` | Allow operate |
| `cross_agent` | `true` | Cross agent |
| `max_depth` | `3` | Max depth |
| `max_active` | `16` | Max active |
| `wait_timeout` | `30` | Wait timeout |
| `read_limit` | `50` | Read limit |
| `read_max_chars` | `20000` | Read max chars |
| `max_wakeups` | `100` | Max wakeups |

## Tools and dependencies

Declared tools: `session_list`, `session_read`, `session_send`, `session_stop`, `session_create`, `session_watch`, `session_wait`

Declared plugin dependencies: none in `depends_on`; resource requirements are checked during setup/use.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.
