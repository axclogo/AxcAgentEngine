.PHONY: test test-cov test-core-cov lint format build clean

PYTHON ?= .venv/bin/python

test:
	$(PYTHON) -m pytest tests/ -v --tb=short

test-cov:
	$(PYTHON) -m pytest tests/ -v --cov=axc_agent_engine --cov-report=html

test-core-cov:
	$(PYTHON) -m pytest tests/core tests/engine tests/runtime tests/tools tests/storage tests/workflow tests/planning tests/tasks \
		tests/plugins/test_collaboration_plugin.py tests/plugins/test_swarm_plugin.py tests/llm/test_auxiliary_accounting.py \
		--cov=axc_agent_engine.agent \
		--cov=axc_agent_engine.engine \
		--cov=axc_agent_engine.interaction \
		--cov=axc_agent_engine.llm.calls \
		--cov=axc_agent_engine.core \
		--cov=axc_agent_engine.runtime \
		--cov=axc_agent_engine.tools \
		--cov=axc_agent_engine.storage \
		--cov=axc_agent_engine.workflow \
		--cov=axc_agent_engine.planning \
		--cov=axc_agent_engine.tasks \
		--cov=axc_agent_engine.plugins.strategy \
		--cov=axc_agent_engine.plugins.strategy_selection \
		--cov=axc_agent_engine.plugins.strategies \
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
