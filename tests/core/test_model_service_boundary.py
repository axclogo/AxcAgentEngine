"""Model calls resolve selected services and preserve scope isolation. 模型调用解析选定服务并保持作用域隔离。"""

import pytest

from axc_agent_engine.extensions.model_calls import AUXILIARY_MODEL, auxiliary_text, bind_model_services
from axc_agent_engine.kernel import Kernel
from tests.kernel.helpers import make_plugin


async def test_auxiliary_calls_require_explicit_scope_and_provider():
	with pytest.raises(RuntimeError, match="explicitly bound"):
		await auxiliary_text(None, "prompt", purpose="test")
	kernel = Kernel()
	with bind_model_services(kernel.scope), pytest.raises(LookupError, match="auxiliary_model"):
		await auxiliary_text(None, "prompt", purpose="test")
	await kernel.close()


async def test_auxiliary_provider_can_be_replaced_without_inheriting_official_implementation():
	calls = []

	async def replacement(model, prompt, *, purpose, **options):
		calls.append((model, prompt, purpose, options))
		return "replacement"

	kernel = Kernel()
	kernel.mount_sync(
		[
			make_plugin(
				"host_model", lambda scope: scope.provide(AUXILIARY_MODEL, replacement), provides=(AUXILIARY_MODEL,)
			)
		]
	)
	model = object()
	with bind_model_services(kernel.scope):
		assert await auxiliary_text(model, "hello", purpose="host", temperature=0) == "replacement"
	assert calls == [(model, "hello", "host", {"temperature": 0})]
	with pytest.raises(RuntimeError, match="explicitly bound"):
		await auxiliary_text(model, "after", purpose="host")
	await kernel.close()
