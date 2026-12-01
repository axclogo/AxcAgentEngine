"""FastAPI 应用工厂。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
	from fastapi import FastAPI

from axc_agent_engine._version import __version__
from axc_agent_engine.extensions.agent_ports import AgentHostPort
from axc_agent_engine.extensions.models import AgentModels

logger = logging.getLogger(__name__)


def create_app(engine: AgentHostPort, models: AgentModels, agents_dir: str = "") -> FastAPI:
	"""Create the FastAPI application.
	创建 FastAPI 应用"""
	from fastapi import FastAPI
	from fastapi.responses import JSONResponse
	from starlette.requests import Request

	from axc_agent_engine.adapters.api.deps import EngineState
	from axc_agent_engine.adapters.api.routes.chat import create_chat_router
	from axc_agent_engine.adapters.api.routes.health import router as health_router
	from axc_agent_engine.extensions.errors import (
		AxcError,
		CancelledError,
		ConfigError,
		ProviderError,
		SchemaError,
		TimeoutError,
		ToolError,
	)

	app = FastAPI(title="AxcAgentEngine", version=__version__)
	state = EngineState(engine=engine, agents_dir=agents_dir, models=models)
	app.state.engine_state = state

	_ERROR_STATUS_MAP: dict[type, int] = {
		ProviderError: 502,
		TimeoutError: 504,
		ConfigError: 400,
		CancelledError: 499,
		SchemaError: 400,
		ToolError: 500,
	}

	@app.exception_handler(AxcError)
	async def axc_error_handler(request: Request, exc: AxcError) -> JSONResponse:
		status_code = 500
		for err_cls, code in _ERROR_STATUS_MAP.items():
			if isinstance(exc, err_cls):
				status_code = code
				break
		return JSONResponse(status_code=status_code, content={"error": type(exc).__name__, "detail": str(exc)})

	app.include_router(health_router)
	app.include_router(create_chat_router(state))

	logger.info(f"API started, agents_dir={agents_dir}")
	return app
