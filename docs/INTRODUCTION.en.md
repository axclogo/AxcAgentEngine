# AxcAgentEngine

**Move from one answer to sustained execution and verifiable delivery.**

AxcAgentEngine is an embeddable agent execution engine. It connects models, tools, planning and collaboration into a working process, so your application can focus on its product and business logic.

[中文](../README.md) · [Get started](GETTING_STARTED.md) · [Documentation](README.md) · [Build a plugin](PLUGIN_DEVELOPMENT.md)

## Your product needs more than a conversation log

A model can answer a question. An application also has to handle changing requirements, slow tools, interrupted work and results that need verification. Delegating to several agents adds another challenge: preserving the original requirements and the evidence produced along the way.

AxcAgentEngine provides the execution machinery for these processes. Run tools, accept new instructions while work is in progress, cancel a run or resume a checkpoint. Add the optional task plugin when collaboration needs explicit requirements, artifacts and host-defined acceptance.

### Let plans respond to what actually happens

Choose among five execution loops: ReAct calls models and tools step by step; POR plans, observes and replans; EO evaluates and revises candidates; CodeAct executes programs; PTC coordinates tool calls through programs. Each is a plugin, and hosts can supply another loop.

### Keep users involved while work is running

Progress events, live input, cancellation and checkpoint recovery let your application show what is happening and respond before the work finishes. Your product retains its own interface and interaction design.

### Give agent handoffs a concrete contract

A conversation between agents is not an acceptance test. The task system carries requirement revisions, dependencies and artifact provenance, then submits results to independent verifiers supplied by the host. Acceptance is an explicit task state.

### Extend capability without giving up ownership

Models, tools, knowledge, memory and execution strategies are composed as plugins. The generic kernel handles registration, dependencies, communication, injection and lifecycle. Your application owns credentials, business data and external resources.

## Where it fits

- Business assistants that coordinate existing application tools.
- Engineering and document workflows with plans, artifacts and acceptance rules.
- Knowledge workspaces combining retrieval, memory and context management.
- Multi-agent workflows that hand off requirements and results explicitly.

## Capabilities

| Area | Included |
| --- | --- |
| Execution | ReAct, POR, EO, CodeAct, PTC, custom loops and progress events |
| Run control | Live input, cancellation, sessions, recovery and forks |
| Extensions | Unified manifests, declared dependencies and scoped services |
| Tools and context | MCP, knowledge, memory, compression and structured output |
| Collaboration | Durable tasks, immutable artifacts and independent acceptance |
| Integration | Python SDK, an OpenAI Chat Completions API subset, tracing and human interaction |

Version 4.0.0 unifies host entry points, plugin boundaries and resource mounts. Existing 3.3.x applications should follow the [migration guide](MIGRATION.md) before changing dependencies.

Start with the [30-line quickstart](GETTING_STARTED.md), then follow the [progressive examples](../examples/README.md) to add tools, approvals, memory and independent acceptance. Consult the [SDK guide](SDK.md), [HTTP API](API.md), or [plugin development guide](PLUGIN_DEVELOPMENT.md) for implementation details.

Python 3.11+ · [Apache-2.0](../LICENSE) · [Contributing](CONTRIBUTING.md)
