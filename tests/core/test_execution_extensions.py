"""Execution extensions preserve authority and task isolation. 执行扩展保持权限与并发隔离。"""

import asyncio

import pytest

from axc_agent_engine.extensions.execution import ExecutionContext
from axc_agent_engine.extensions.execution_hooks import (
	ExecutionHooks,
	bind_execution_hooks,
	current_execution_hooks,
	replace_execution_hooks,
)
from axc_agent_engine.plugin_support.receipts import assert_receipts, carry_receipts, remember_receipts


def test_false_valued_extension_is_not_discarded():
	class FalseHooks(ExecutionHooks):
		def __bool__(self):
			return False

	hooks = FalseHooks()
	with bind_execution_hooks(hooks):
		assert current_execution_hooks() is hooks


def test_nested_binding_cannot_silently_replace_authority():
	hooks = ExecutionHooks()
	with bind_execution_hooks(hooks):
		with pytest.raises(RuntimeError, match="already bound"), bind_execution_hooks(ExecutionHooks()):
			pytest.fail("Nested authority was accepted")
		assert current_execution_hooks() is hooks


def test_explicit_replacement_rejects_stale_owner_and_restores_after_error():
	before = current_execution_hooks()
	outer, inner = ExecutionHooks(), ExecutionHooks()
	with bind_execution_hooks(outer):
		with pytest.raises(RuntimeError, match="changed"), replace_execution_hooks(before, inner):
			pytest.fail("Stale authority was accepted")
		with pytest.raises(OSError), replace_execution_hooks(outer, inner):
			assert current_execution_hooks() is inner
			raise OSError("failure")
		assert current_execution_hooks() is outer
	assert current_execution_hooks() is before


async def test_concurrent_extensions_do_not_leak_and_cancel_restores_binding():
	before = current_execution_hooks()
	first, second = ExecutionHooks(), ExecutionHooks()
	started = asyncio.Event()

	async def cancelled():
		try:
			with bind_execution_hooks(first):
				started.set()
				await asyncio.Future()
		finally:
			assert current_execution_hooks() is before

	worker = asyncio.create_task(cancelled())
	await started.wait()
	with bind_execution_hooks(second):
		await asyncio.sleep(0)
		assert current_execution_hooks() is second
		worker.cancel()
		with pytest.raises(asyncio.CancelledError):
			await worker
		assert current_execution_hooks() is second
	assert current_execution_hooks() is before


def test_task_binding_cannot_displace_an_unrelated_execution_authority():
	from axc_agent_engine.plugins.runtime.task_runtime.domain.binding import bind_task, current_binding

	class CustomAuthority(ExecutionHooks):
		pass

	hooks = CustomAuthority()
	with bind_execution_hooks(hooks):
		with pytest.raises(RuntimeError, match="another extension"), bind_task(None):
			pytest.fail("Task execution displaced another authority")
		assert current_binding() is None
		assert current_execution_hooks() is hooks


@pytest.mark.parametrize("mutation", ["remove", "modify", "role"])
def test_generic_receipts_are_protected_without_task_extension(mutation):
	ctx = ExecutionContext()
	remember_receipts(ctx, "external_tool", {"resource": {"source": "原始证据", "number": 0}})
	messages = carry_receipts(ctx, [{"role": "user", "content": "next"}])
	assert_receipts(ctx, messages)
	if mutation == "remove":
		messages.pop(0)
	elif mutation == "modify":
		messages[0]["content"] = messages[0]["content"].replace("原始证据", "篡改证据")
	else:
		messages[0]["role"] = "assistant"
	with pytest.raises(ValueError, match="required tool context"):
		assert_receipts(ctx, messages)


def test_unknown_checkpoint_authority_requires_its_extension():
	from types import SimpleNamespace

	checkpoint = SimpleNamespace(run_id="run", state={"resume_authority": "external.custom_authority"})
	with pytest.raises(StateConflictError, match="owning execution extension"):
		current_execution_hooks().validate_resume(checkpoint)


@pytest.mark.parametrize("request_id", [None, "", " ", 1, False])
def test_tool_approval_requires_a_nonblank_string_identity(request_id):
	from axc_agent_engine.extensions.approval import ToolApproval

	with pytest.raises(ValueError, match="identity"):
		ToolApproval(status="approved", request_id=request_id)


@pytest.mark.parametrize("request_id", ["", "unexpected"])
def test_unrequested_approval_cannot_carry_identity(request_id):
	from axc_agent_engine.extensions.approval import ToolApproval

	with pytest.raises(ValueError, match="identity"):
		ToolApproval(request_id=request_id)


@pytest.mark.parametrize("number", [float("inf"), float("-inf"), float("nan")])
def test_non_json_receipt_is_rejected_before_storing(number):
	ctx = ExecutionContext()
	with pytest.raises(ValueError):
		remember_receipts(ctx, "external_tool", {"ref": {"number": number}})
	assert ctx.runtime.required_tool_context == {}


def test_task_receipt_corruption_preserves_domain_error_code():
	from axc_agent_engine.plugins.runtime.task_runtime.domain.execution_hooks import TaskExecutionHooks
	from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError, TaskErrorCode

	ctx = ExecutionContext()
	remember_receipts(ctx, "source", {"record": {"value": "authoritative"}})
	with bind_execution_hooks(TaskExecutionHooks()), pytest.raises(TaskError) as caught:
		assert_receipts(ctx, [])
	assert caught.value.code == TaskErrorCode.INVALID_CONTRACT


def test_existing_lossless_tool_receipt_does_not_consume_budget_twice():
	ctx = ExecutionContext()
	remember_receipts(ctx, "source", {"record": {"value": "authoritative"}})
	messages = [{"role": "tool", "name": "source", "content": '{"value":"authoritative"}'}]
	assert carry_receipts(ctx, messages) == messages
	assert_receipts(ctx, messages)


def test_task_contract_import_and_ordinary_por_do_not_load_task_implementation():
	import subprocess
	import sys

	code = """
import asyncio
import sys
from axc_agent_engine.plugins.runtime.task_runtime.contracts import TASKS
assert not any(name.startswith('axc_agent_engine.plugins.runtime.task_runtime.domain') for name in sys.modules)
from axc_agent_engine.plugins.general.reasoning.por.plugin import PORLoop
from axc_agent_engine.extensions.events import Event
from axc_agent_engine.extensions.execution import ExecutionContext, ExecutionServices
from axc_agent_engine.extensions.runtime_services import REACT_LOOP_FACTORY
from axc_agent_engine.kernel import Scope
from types import SimpleNamespace

async def ordinary(message, state):
    yield Event.done('ordinary response')

async def run():
    scope = Scope()
    scope.provide(REACT_LOOP_FACTORY, lambda runtime, handoff=None: SimpleNamespace(run=ordinary))
    runtime = SimpleNamespace(context=ExecutionContext(services=ExecutionServices(capabilities=scope)))
    loop = PORLoop(runtime, 'auto', 1)
    events = [event async for event in loop.run('hello', None)]
    assert events[-1].content == 'ordinary response'
    assert not any(name.startswith('axc_agent_engine.plugins.runtime.task_runtime.domain') for name in sys.modules)

asyncio.run(run())
"""
	result = subprocess.run([sys.executable, "-c", code], check=False, capture_output=True, text=True, timeout=20)
	assert result.returncode == 0, result.stderr


from axc_agent_engine.extensions.errors import StateConflictError
