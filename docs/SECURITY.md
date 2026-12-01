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

## Dependency Security

This checkout does not contain a GitHub Actions security-audit workflow. Run
dependency and secret audits explicitly before release, as described in the
[development guide](CONTRIBUTING.md#提交与发布). Hosts must also audit their actual
deployment dependencies, including the `api`, `mcp`, and `workflow` extras and
external sandbox/provider integrations. Knowledge has no separate install extra.


Audit the exact third-party dependencies installed in the production environment, including enabled extras.
Use an isolated environment to export a pinned requirements file, then run
`pip-audit -r requirements.txt --no-deps --disable-pip`. Include host-selected clients and command sandbox
integrations in the deployment audit; they are not covered by checking the core package alone.

Scan intended release files for secrets, including new untracked files, while excluding ignored caches.
For example, use `detect-secrets scan --all-files` and review each finding to distinguish examples from
real credentials. Do not publish detected credentials or store audit output with secrets in the repository.

See the [security model](SECURITY_MODEL.md) for capability, task-authority and resource boundaries.
