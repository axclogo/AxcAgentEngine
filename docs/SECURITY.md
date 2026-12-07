# Security Policy

## Supported Versions

Security fixes are applied to the latest released minor version unless a release
note says otherwise. Unreleased source changes require their own validation;
a local candidate version does not imply a published security release.

## Reporting a Vulnerability

Do not open a public issue for a suspected vulnerability.

Use GitHub private vulnerability reporting when enabled, or a private contact
channel explicitly published by the repository maintainers. Do not include
secrets or exploit details in a public issue to request that channel.

Please include:

- Affected version or commit.
- Minimal reproduction steps.
- Impact assessment.
- Whether the issue requires a malicious prompt, malicious tool output, or
  untrusted configuration.
- Any logs with secrets removed.

## Security Model

AxcAgentEngine is an execution engine. It can run tools, call models, read and
write files, call HTTP endpoints, execute commands, and load plugins depending
on Agent YAML and host configuration. Treat Agent YAML, plugins, skills, MCP
servers, and tool configuration as trusted code/configuration unless your host
application adds its own review and sandboxing layer.

High-risk capabilities include:

- `shell`
- `python_exec`
- `pip_install`
- `file_write`
- `http_request`
- `memory_write`
- `memory_delete`
- `agent_call`

Tools with a non-empty capability are denied unless that capability is listed in
`runtime.allowed_capabilities` or a custom `PolicyEvaluator` allows it.

## Production Guidance

- Use a dedicated workspace directory per tenant/user/session when tools can
  access files.
- Inject a production `CommandExecutor` backed by Docker, nsjail, Firecracker,
  or another strong sandbox for command/Python execution.
- Do not expose Agent YAML editing to untrusted users without review.
- Restrict outbound HTTP with allowlists when possible.
- Treat MCP servers as trusted executables.
- Store secrets outside Agent YAML and expand them in host code.
- Use persistent audit sinks and checkpoint stores for regulated environments.

## Optional Burr telemetry

The optional Burr workflow adapter disables usage telemetry for its own calls by default,
independently of `BURR_TELEMETRY_ENABLED` or a previously imported Burr module. To opt in,
construct `BurrWorkflowRuntime(telemetry_enabled=True)` in the explicitly selected workflow
factory; see the [workflow plugin guide](../axc_agent_engine/plugins/runtime/workflow_runtime/README.md).
Only a Python boolean is accepted. Installing the `workflow` extra alone does not select Burr.

This adapter supports the declared `burr>=0.40.2,<0.41` dependency range; the telemetry
boundary is verified against Burr 0.40.2. That version exposes `disable_telemetry()` but no
matching enable or scoped API. The adapter therefore restores Burr's process-wide flag
after each synchronous Burr call, serializing its own calls across runtime instances and
threads. It does not modify environment variables or permanently change the host's Burr
setting. This is not process isolation: concurrent Burr calls made directly by host code
do not participate in that lock. Hosts using Burr outside this adapter must apply their
own telemetry policy; earlier imports or already queued telemetry cannot be undone.

When enabled, Burr 0.40.2 sends usage events to `https://app.posthog.com/capture/` containing
an anonymous identifier, OS and Python information, Burr/telemetry versions, and invoked
function names. These adapter events do not contain model prompts, workflow inputs or tool
results. Burr's own per-process event limit still applies. Regression tests intercept the
actual HTTP send boundary and do not transmit these events.

Importing Burr 0.40.2's telemetry module reads `~/.burr.conf` and may create or update it
with an anonymous identifier even when reporting is disabled. The default-off switch
prevents adapter-triggered network reporting, not this upstream import-time file access.
Use the default in-memory workflow if importing Burr and its configuration-file access
are not appropriate for the host environment.

## Dependency Security

This checkout does not contain a GitHub Actions security-audit workflow. Run
dependency and secret audits explicitly before release, as described in the
[development guide](CONTRIBUTING.md#提交与发布). Hosts must also audit their actual
deployment dependencies, including the `api`, `mcp`, `webfetch`, and `workflow` extras and
external sandbox/provider integrations. The `knowledge`, `media`, `video-editing` and `interaction` extras must be included when enabled.


Audit the exact third-party dependencies installed in the production environment, including enabled extras.
Use an isolated environment to export a pinned requirements file, then run
`pip-audit -r requirements.txt --no-deps --disable-pip`. Include host-selected clients and command sandbox
integrations in the deployment audit; they are not covered by checking the core package alone.

Scan intended release files for secrets, including new untracked files, while excluding ignored caches.
For example, use `detect-secrets scan --all-files` and review each finding to distinguish examples from
real credentials. Do not publish detected credentials or store audit output with secrets in the repository.

See the [security model](SECURITY_MODEL.md) for capability, task-authority and resource boundaries.
