"""FastAPI 应用工厂。"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
	from fastapi import FastAPI

from axc_agent_engine._version import __version__
from axc_agent_engine.extensions.agent_ports import Host
from axc_agent_engine.extensions.models import AgentModels

logger = logging.getLogger(__name__)


def create_app(host: Host, models: AgentModels, agents_dir: str | None = None) -> FastAPI:
	"""Create the FastAPI application.
	创建 FastAPI 应用"""
	from fastapi import FastAPI
	from fastapi.responses import JSONResponse
	from starlette.requests import Request

	from axc_agent_engine.adapters.api.deps import HostState
	from axc_agent_engine.adapters.api.routes.chat import create_chat_router
	from axc_agent_engine.adapters.api.routes.health import router as health_router
	from axc_agent_engine.extensions.errors import (
		AxcError,
		ExecutionCancelledError,
		ExecutionTimeoutError,
		InvalidArgumentError,
		NotFoundError,
		ProviderError,
		StateConflictError,
		ToolError,
	)

	app = FastAPI(title="AxcAgentEngine", version=__version__)
	state = HostState(host=host, agents_dir=agents_dir, models=models)
	app.state.host_state = state

	_ERROR_STATUS_MAP: dict[type, int] = {
		ProviderError: 502,
		InvalidArgumentError: 400,
		NotFoundError: 404,
		StateConflictError: 409,
		ExecutionTimeoutError: 504,
		ExecutionCancelledError: 499,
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
