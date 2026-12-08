# sessions

[中文](README.zh-CN.md)

## Purpose

Expose bounded inspection and operation of host-owned Agent sessions.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, SessionsPlugin

registry = PluginRegistry()
registry.register_plugin(SessionsPlugin)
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

`max_wakeups` is validated configuration for the host notice dispatcher. The host reads it from the Agent configuration and passes it to `decide_notice_delivery`; this plugin neither dispatches notices nor maintains a second wakeup counter.

## Tools and dependencies

Declared tools: `session_list`, `session_read`, `session_send`, `session_stop`, `session_create`, `session_watch`, `session_wait`

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately. The plugin declares the required resource `sessions.service`; enabling it without that mount fails initialization, and the host retains ownership and closes the service only after its consumers.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host API

Import session service contracts and notice helpers only from `axc_agent_engine.plugins.general.coordination.sessions.host`.
The package root exports the behavior plugin, not a second copy of these host APIs.

```python
from axc_agent_engine.plugins.general.coordination.sessions.host import (
	SessionCaller,
	SessionInfo,
	SessionMessage,
	SessionService,
	build_notice_id,
	decide_notice_delivery,
	format_completion_notice,
)

agent = await template.instantiate(models=models, mounts={"sessions.service": service})
message_id = build_notice_id("target-session", "target-run")
text = format_completion_notice(title="Review", agent_name="reviewer", status="done", last_reply="Reviewed")
action = decide_notice_delivery(caller_state="idle", auto_wakeups=0, max_wakeups=100)
```

The host implements `SessionService`, including permission checks and durable writes. All its methods are async;
this plugin never owns or closes that service. `SessionInfo` and `SessionMessage` are immutable records;
`SessionCaller.to_dict()` returns a new caller dictionary and a shallow copy of its provenance.

| Service method | Result and host responsibility |
| --- | --- |
| `list_sessions(caller, filters)` | `list[SessionInfo]`; list authorized sessions without starting runs |
| `read(caller, session_id, since, limit)` | `list[SessionMessage]`; read committed messages after the optional cursor |
| `send(caller, session_id, text, max_active)` | dictionary with `accepted` and message identity/reason; append input and start or steer a run |
| `create(caller, agent_name, text, title, max_active)` | dictionary with `accepted` and session identity/reason; create the session and initial run |
| `stop(caller, session_id)` | dictionary with `stopped` and `status`; stop the current run, not delete history |
| `watch(caller, session_id, enabled)` | `None`; persist or remove a completion subscription |
| `authorize(caller, session_id, level, cross_agent)` | `granted`, `denied` or `unavailable`; enforce host authority |

The protocol does not wrap host failures or provide a storage fallback. Session tools translate their documented
argument/authorization failures; other host implementation failures propagate through execution.

| Notice helper | Result, errors and side effects |
| --- | --- |
| `build_notice_id(target_session_id, target_run_id)` | Stable `str`; non-string/blank IDs raise `ValueError`; no storage access or delivery |
| `format_completion_notice(*, title, agent_name, status, last_reply, max_chars=4000)` | Three-line `str`; invalid text types raise `TypeError`, unknown status or negative/non-integer cap raises `ValueError`; truncates only the reply, zero retains no reply characters |
| `decide_notice_delivery(*, caller_state, auto_wakeups, max_wakeups)` | `start`, `inject`, `hold` or `drop`; invalid state/negative or non-integer counts raise `ValueError`; zero max means unlimited, no run is started by this pure function |

`NOTICE_STATUSES` and `CALLER_STATES` enumerate accepted inputs for host validation and UI state mapping.
The ID percent-encodes each session/run component independently, so colons, percent signs and Unicode cannot collide across components.
Hosts persist and deliver notices themselves, using the stable ID to deduplicate. See [session operations](../../../../../docs/SESSIONS.md)
for wakeup accounting and authorization. Regression: `tests/acceptance/test_graph_sessions_host.py` and `tests/plugins/test_sessions_notices.py`.

When `session_read.limit` is omitted, its default is the smaller of 20 and `read_limit`; an explicitly supplied out-of-range value is rejected.
