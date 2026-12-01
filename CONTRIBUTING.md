# Contributing to AxcAgentEngine

## Development Setup

```bash
git clone https://github.com/axclogo/AxcAgentEngine.git
cd AxcAgentEngine
pip install -e ".[dev]"
pre-commit install
python -m pytest
```

## Code Style

- Follow [ENGINE_DEVELOPMENT_RULES.md](ENGINE_DEVELOPMENT_RULES.md): Python 3.11+, full type hints, tabs, 120-column lines, small functions and explicit parameters.
- Prefer small functions and explicit module boundaries.
- All network, storage, and model IO should be async.
- Keep public API changes narrow and documented.
- Run `ruff check`, `ruff format --check`, `mypy`, and `pytest` before committing.
- Use `pre-commit run --all-files` before opening a pull request when practical.

Recommended local validation:

```bash
python -m pytest --cov=axc_agent_engine --cov-fail-under=95
make test-core-cov
python -m compileall -q axc_agent_engine
ruff check axc_agent_engine tests examples
ruff format --check axc_agent_engine tests examples
python -m mypy axc_agent_engine
python -m build
twine check dist/*
```

## Pull Request Process

1. Fork the repo and create a branch from `main`
2. Add tests for any new functionality
3. Ensure all tests pass: `python -m pytest tests/ -v`
4. Ensure lint passes: `ruff check axc_agent_engine tests examples`
5. Update docs for public behavior changes
6. Submit a PR with a clear description

## Plugin Development

See `docs/PLUGIN_DEVELOPMENT.md` and `examples/05_custom_plugin/` and `examples/08_custom_loop/`.

Plugins inherit `BasePlugin`. Execution drivers subclass `ExecutionStrategyPlugin` from
`axc_agent_engine.plugins.strategy` and implement its per-run loop factory. Exercise concurrent sessions, cancellation, early stream close, denied tools, and persisted state across plugin versions with the helpers in `axc_agent_engine.plugins.testing`. The [strategy contract](docs/PLUGIN_DEVELOPMENT.md#testing-a-host-strategy) includes fixture requirements and an offline test command.

## API Compatibility

The OpenAI-compatible HTTP API is a documented subset. Any change to request
parameters, stream chunks, error shape, or `/v1/capabilities` must update
`docs/API.md` and `tests/api/test_api_chat.py`.

## Security-Sensitive Changes

Changes touching tools, command execution, HTTP requests, MCP, plugin loading,
workspace validation, memory, or persistence should include tests and should be
reviewed against `SECURITY.md` and `docs/SECURITY_MODEL.md`.

## Reporting Issues

Use GitHub Issues. Include:
- Python version
- AxcAgentEngine version
- Minimal reproduction steps
- Expected vs actual behavior
