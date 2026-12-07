# human_in_the_loop

[中文](README.zh-CN.md)

## Purpose

Request human input and approval for tool calls and reconciliation proposals.

## Registration and configuration

```python
from axc_agent_engine.host import PluginRegistry, HumanInTheLoopPlugin

registry = PluginRegistry()
registry.register_plugin(HumanInTheLoopPlugin)
```

```yaml
plugins:
  human_in_the_loop:
    enabled: true
```

Register the class in the host plugin registry before enabling it in Agent YAML. Runtime resources belong to the host and must be injected explicitly; YAML contains configuration values only.

## Configuration

| Option | Default | Description |
| --- | --- | --- |
| `risk_threshold` | `"dangerous"` | Risk threshold |
| `approval_timeout` | `300` | Seconds to wait for tool approval |
| `ask_human_timeout` | `60` | Seconds to wait for a question reply before returning skipped guidance |
| `auto_approve` | `[]` | Auto approve |
| `ask_human` | `true` | Ask human |

## Tools and dependencies

Declared tools: `ask_human`

The `behavior` entrypoint declares no hard plugin dependencies. Required runtime interfaces, if any, come from [manifest.json](manifest.json) and are checked before Agent initialization; host resources are injected separately.

The behavior manifest requires `RISK_CLASSIFIER` and `TOOL_PREVIEW`. Pass a host `InteractionChannel` through `RunOptions(interaction_channel=channel)` and answer its requests with `channel.reply_to_request(request_id, reply={"approved": True})` or `reply={"answer": "..."}`. Missing channels or approval timeouts reject calls requiring approval; they never approve implicitly. A missing question channel is a tool error; an expired question returns durable `skipped` guidance so the Agent can continue unrelated work and report the unresolved item.

## Source and validation

Entry: [plugin.py](plugin.py). The configuration schema and public declarations are authoritative; optional features may require additional host resources. See the [plugin development guide](../../../../../docs/PLUGIN_DEVELOPMENT.md) and [declaration catalog](../../../../../docs/PLUGIN_DECLARATIONS.md).

## Manifest and registration

[manifest.json](manifest.json) is the registration metadata source. It declares package identity, version, description, and separate service/plugin dependencies for each entrypoint. The host explicitly selects an entrypoint; registration validates the manifest before initialization. A manifest does not install dependencies or construct host resources.

## Host entry point

Register `HumanInTheLoopPlugin` from `axc_agent_engine.host`. This plugin requires no additional plugin-specific host interface or separate `host.py` import. Configure its declared options and inject the existing main-host resources as described above; do not import its implementation or prompts. Resource ownership and public Agent/Task operations remain with the main host.

Every ApprovalRequest includes risk_level: safe, moderate, dangerous or blocked. The plugin asks RISK_CLASSIFIER to classify the actual tool name and arguments using the tool declaration risk as a baseline; the official classifier escalates using parameter and shell rules. Threshold and auto_approve control whether a request is emitted. Approval does not grant capabilities or bypass other policy prohibitions. InteractionChannel rejects missing/invalid levels before publishing, and invalid classifier levels fail explicitly.

When `risk_guard` is enabled, approval uses the effective risk of this invocation after custom-rule escalation, while retaining the configured auto-approval list and threshold. Other concurrent calls keep their own risk and approval state.
