"""Resolve auxiliary model calls through the active service scope. 通过活动服务作用域解析辅助模型调用。"""

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Protocol

from axc_agent_engine.extensions.model_provider import LLMProvider
from axc_agent_engine.kernel import Scope, ServiceKey


class AuxiliaryModelPort(Protocol):
	async def __call__(self, model: LLMProvider | None, prompt: str, *, purpose: str, **kwargs: Any) -> str: ...


AUXILIARY_MODEL = ServiceKey[AuxiliaryModelPort]("runtime.auxiliary_model")
_model_services: ContextVar[Scope | None] = ContextVar("model_services", default=None)


@contextmanager
def bind_model_services(scope: Scope) -> Iterator[None]:
	"""Bind explicit services without selecting a provider. 显式绑定服务，不选择具体实现。"""
	token = _model_services.set(scope)
	try:
		yield
	finally:
		_model_services.reset(token)


async def auxiliary_text(model: LLMProvider | None, prompt: str, *, purpose: str, **kwargs: Any) -> str:
	scope = _model_services.get()
	if scope is None:
		raise RuntimeError("Auxiliary model calls require an explicitly bound service scope")
	return await scope.require(AUXILIARY_MODEL)(model, prompt, purpose=purpose, **kwargs)
