.PHONY: test test-cov test-core-cov lint format build clean

PYTHON ?= .venv/bin/python

test:
	$(PYTHON) -m pytest tests/ -v --tb=short

test-cov:
	$(PYTHON) -m pytest tests/ -v --cov=axc_agent_engine --cov-report=html

test-core-cov:
	$(PYTHON) -m pytest tests/ \
		--cov=axc_agent_engine.kernel \
		--cov=axc_agent_engine.bundles \
		--cov=axc_agent_engine.extensions \
		--cov=axc_agent_engine.plugins.runtime.agent_runtime \
		--cov=axc_agent_engine.plugins.runtime.model_runtime \
		--cov=axc_agent_engine.plugins.runtime.tool_runtime \
		--cov=axc_agent_engine.plugins.runtime.session_runtime \
		--cov=axc_agent_engine.plugins.runtime.workflow_runtime \
		--cov=axc_agent_engine.plugins.runtime.task_runtime \
		--cov=axc_agent_engine.plugins.general.reasoning.react \
		--cov=axc_agent_engine.plugins.general.reasoning.por \
		--cov=axc_agent_engine.adapters.storage \
		--cov-report=term-missing:skip-covered \
		--cov-fail-under=98 --cov-precision=2 -q

lint:
	$(PYTHON) -m ruff check axc_agent_engine tests examples

format:
	$(PYTHON) -m ruff format axc_agent_engine tests examples

build:
	$(PYTHON) -m build

clean:
	rm -rf dist/ build/ *.egg-info .pytest_cache .ruff_cache htmlcov coverage.xml
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null || true
