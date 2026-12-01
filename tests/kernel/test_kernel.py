"""Kernel contracts cover ownership and activation failures. 基座契约覆盖所有权和激活失败。"""

import asyncio
import gc
import weakref

import pytest

from axc_agent_engine.kernel import Kernel, Scope, ServiceKey
from tests.kernel.helpers import make_plugin

NUMBER = ServiceKey[int]("number", int)
TEXT = ServiceKey[str]("text", str)


def provider(name="number", value=3):
	return make_plugin(name, lambda scope: scope.provide(NUMBER, value), provides=(NUMBER,))


async def test_dependency_order_and_declared_access():
	kernel = Kernel()
	consumer = make_plugin(
		"consumer", lambda s: s.provide(TEXT, str(s.require(NUMBER))), provides=(TEXT,), requires=(NUMBER,)
	)
	await kernel.mount([consumer, provider()])
	assert kernel.require(TEXT) == "3"
	with pytest.raises(ValueError, match="dependants"):
		await kernel.unmount("number")
	await kernel.close()
	with pytest.raises(RuntimeError):
		kernel.require(NUMBER)


@pytest.mark.parametrize(
	"plugins",
	[
		[provider(), provider()],
		[provider(), provider("duplicate")],
		[make_plugin("missing", lambda s: None, requires=(NUMBER,))],
		[
			make_plugin("a", lambda s: None, provides=(NUMBER,), requires=(TEXT,)),
			make_plugin("b", lambda s: None, provides=(TEXT,), requires=(NUMBER,)),
		],
	],
)
async def test_invalid_dependency_graph_has_no_effects(plugins):
	kernel = Kernel()
	with pytest.raises(ValueError):
		await kernel.mount(plugins)
	assert kernel.scope._services == {}
	await kernel.close()


async def test_missing_publication_rolls_back_prior_plugins_in_reverse():
	events = []

	def setup(scope):
		scope.provide(NUMBER, 2)
		scope.defer(lambda: events.append("cleanup"))

	kernel = Kernel()
	with pytest.raises(ValueError, match="did not provide"):
		await kernel.mount(
			[make_plugin("valid", setup, provides=(NUMBER,)), make_plugin("invalid", lambda s: None, provides=(TEXT,))]
		)
	assert events == ["cleanup"]
	with pytest.raises(LookupError):
		kernel.require(NUMBER)
	await kernel.mount([provider()])
	await kernel.close()


async def test_sync_failure_withdraws_services_and_retains_cleanup():
	events = []

	def setup(scope):
		scope.provide(NUMBER, 2)
		scope.defer(lambda: events.append("closed"))
		raise AssertionError("setup failed")

	kernel = Kernel()
	with pytest.raises(AssertionError, match="setup failed"):
		kernel.mount_sync([make_plugin("broken", setup, provides=(NUMBER,))])
	with pytest.raises(LookupError):
		kernel.require(NUMBER)
	with pytest.raises(RuntimeError, match="cleanup"):
		kernel.mount_sync([provider()])
	await kernel.close()
	assert events == ["closed"]


async def test_async_setup_is_rejected_by_sync_mount():
	async def setup(scope):
		scope.provide(NUMBER, 1)

	kernel = Kernel()
	with pytest.raises(TypeError, match="synchronous"):
		kernel.mount_sync([make_plugin("async", setup, provides=(NUMBER,))])
	await kernel.close()


async def test_children_inherit_services_and_prevent_provider_unmount():
	kernel = Kernel()
	kernel.mount_sync([provider()])
	child = kernel.child()
	child.mount_sync(
		[make_plugin("child", lambda s: s.provide(TEXT, str(s.require(NUMBER))), provides=(TEXT,), requires=(NUMBER,))]
	)
	assert child.require(TEXT) == "3"
	with pytest.raises(LookupError):
		kernel.require(TEXT)
	with pytest.raises(ValueError, match="child"):
		await kernel.unmount("number")
	await kernel.close()
	with pytest.raises(RuntimeError):
		child.require(TEXT)


async def test_scope_shadowing_does_not_mutate_parent():
	kernel = Kernel()
	kernel.mount_sync([provider()])
	child = kernel.child()
	child.mount_sync([provider(value=8)])
	assert child.require(NUMBER) == 8
	assert kernel.require(NUMBER) == 3
	await child.close()
	assert kernel.require(NUMBER) == 3
	await kernel.close()


async def test_event_registration_is_owned_and_scoped():
	events = []
	kernel = Kernel()
	kernel.mount_sync([make_plugin("parent", lambda s: s.on("event", lambda data: events.append(("parent", data))))])
	child = kernel.child()
	child.mount_sync([make_plugin("child", lambda s: s.on("event", lambda data: events.append(("child", data))))])
	await child.scope.emit("event", 1)
	await kernel.scope.emit("event", 2)
	assert events == [("parent", 1), ("child", 1), ("parent", 2)]
	await child.unmount("child")
	await child.scope.emit("event", 3)
	assert events[-1] == ("parent", 3)
	await kernel.close()


async def test_serial_transform_and_parallel_error_propagate():
	kernel = Kernel()
	kernel.scope.on("transform", lambda n: n + 1)
	kernel.scope.on("transform", lambda n: n * 3)
	assert await kernel.scope.transform("transform", 2) == 9
	closed = asyncio.Event()

	async def wait(data):
		try:
			await asyncio.Event().wait()
		finally:
			closed.set()

	async def fail(data):
		await asyncio.sleep(0)
		raise ValueError("event failure")

	kernel.scope.on("parallel", wait)
	kernel.scope.on("parallel", fail)
	with pytest.raises(ExceptionGroup, match="TaskGroup"):
		await kernel.scope.parallel("parallel")
	assert closed.is_set()
	await kernel.close()


async def test_cleanup_failure_keeps_service_and_retries_only_failed_effect():
	calls = []

	def cleanup():
		calls.append("retry")
		if calls.count("retry") == 1:
			raise OSError("close failed")

	def setup(scope):
		scope.provide(NUMBER, 3)
		scope.defer(cleanup)
		scope.defer(lambda: calls.append("once"))

	kernel = Kernel()
	kernel.mount_sync([make_plugin("number", setup, provides=(NUMBER,))])
	with pytest.raises(ExceptionGroup, match="cleanup"):
		await kernel.unmount("number")
	assert kernel.require(NUMBER) == 3
	await kernel.unmount("number")
	assert calls == ["once", "retry", "retry"]
	await kernel.close()


async def test_cancelled_activation_rolls_back_every_resource():
	entered, disposed = asyncio.Event(), asyncio.Event()

	async def setup(scope):
		scope.defer(disposed.set)
		scope.provide(NUMBER, 3)
		entered.set()
		await asyncio.Event().wait()

	kernel = Kernel()
	operation = asyncio.create_task(kernel.mount([make_plugin("number", setup, provides=(NUMBER,))]))
	await entered.wait()
	operation.cancel()
	with pytest.raises(asyncio.CancelledError):
		await operation
	assert disposed.is_set()
	with pytest.raises(LookupError):
		kernel.require(NUMBER)
	await kernel.close()


@pytest.mark.parametrize(
	"setup,error",
	[
		(lambda scope: scope.provide(TEXT, "undeclared"), ValueError),
		(lambda scope: scope.require(TEXT), ValueError),
		(lambda scope: scope.provide(NUMBER, "wrong type"), TypeError),
	],
)
async def test_service_contract_misuse_fails(setup, error):
	kernel = Kernel()
	with pytest.raises(error):
		await kernel.mount([make_plugin("invalid", setup, provides=(NUMBER,))])
	await kernel.close()


@pytest.mark.parametrize(
	"factory",
	[
		lambda: ServiceKey(" "),
		lambda: make_plugin("", lambda s: None),
		lambda: make_plugin("duplicate", lambda s: None, provides=(NUMBER, NUMBER)),
	],
)
def test_invalid_declarations_fail_at_construction(factory):
	with pytest.raises(ValueError):
		factory()


async def test_scope_child_owns_cleanup_and_duplicate_publication_is_rejected():
	kernel = Kernel()
	kernel.scope.provide(NUMBER, 3)
	child = kernel.scope.child()
	child.provide(NUMBER, 7)
	with pytest.raises(ValueError, match="Duplicate"):
		child.provide(NUMBER, 8)
	with pytest.raises(TypeError):
		child.require(ServiceKey("number", str))
	with pytest.raises(ValueError):
		child.on("", lambda value: None)
	await kernel.close()
	assert child._closed
	with pytest.raises(RuntimeError):
		child.defer(lambda: None)


@pytest.mark.parametrize("sync", [False, True])
async def test_setup_cannot_return_an_undeclared_result(sync):
	kernel = Kernel()
	with pytest.raises(TypeError, match="return None"):
		if sync:
			kernel.mount_sync([make_plugin("invalid", lambda scope: "unexpected")])
		else:
			await kernel.mount([make_plugin("invalid", lambda scope: "unexpected")])
	await kernel.close()


async def test_failed_rollback_retains_cleanup_and_original_error():
	calls = []
	original = ValueError("activation")

	def dispose():
		calls.append(1)
		if len(calls) == 1:
			raise OSError("cleanup")

	def setup(scope):
		scope.defer(dispose)
		raise original

	kernel = Kernel()
	with pytest.raises(ExceptionGroup) as caught:
		await kernel.mount([make_plugin("invalid", setup)])
	assert caught.value.exceptions[0] is original
	await kernel.close()
	assert len(calls) == 2


async def test_cancelled_close_keeps_one_shared_cleanup_operation():
	entered, release = asyncio.Event(), asyncio.Event()
	calls = []

	async def cleanup():
		calls.append(1)
		entered.set()
		await release.wait()

	kernel = Kernel()
	kernel.mount_sync([make_plugin("resource", lambda scope: scope.defer(cleanup))])
	first = asyncio.create_task(kernel.close())
	await entered.wait()
	first.cancel()
	with pytest.raises(asyncio.CancelledError):
		await first
	second = asyncio.create_task(kernel.close())
	release.set()
	await second
	assert calls == [1]
	assert kernel.scope._closed


async def test_mutation_is_serialized_and_closing_provider_rejects_new_consumers():
	entered, release = asyncio.Event(), asyncio.Event()

	async def setup(scope):
		entered.set()
		await release.wait()
		scope.provide(NUMBER, 3)

	kernel = Kernel()
	operation = asyncio.create_task(kernel.mount([make_plugin("number", setup, provides=(NUMBER,))]))
	await entered.wait()
	with pytest.raises(RuntimeError, match="mutation"):
		await kernel.unmount("number")
	with pytest.raises(RuntimeError, match="mutation"):
		await kernel.close()
	release.set()
	await operation
	await kernel.close()


async def test_closing_provider_cannot_acquire_new_dependants():
	failed = False

	def cleanup():
		nonlocal failed
		if not failed:
			failed = True
			raise OSError("close")

	def setup(scope):
		scope.provide(NUMBER, 3)
		scope.defer(cleanup)

	kernel = Kernel()
	kernel.mount_sync([make_plugin("number", setup, provides=(NUMBER,))])
	with pytest.raises(ExceptionGroup):
		await kernel.unmount("number")
	with pytest.raises(RuntimeError, match="closing"):
		await kernel.mount([make_plugin("consumer", lambda scope: None, requires=(NUMBER,))])
	await kernel.close()


async def test_child_scope_borrow_blocks_provider_unload_until_closed():
	kernel = Kernel()
	kernel.mount_sync([provider()])
	child = kernel.scope.child().child()
	assert child.require(NUMBER) == 3
	with pytest.raises(ValueError, match="dependants"):
		await kernel.unmount("number")
	await child.close()
	await kernel.unmount("number")
	await kernel.close()


async def test_direct_nested_kernel_dependency_and_shutdown_order():
	closed = []
	parent = Kernel()
	parent.mount_sync([provider()])
	child = Kernel(parent.scope)

	def setup(scope):
		scope.defer(lambda: closed.append(scope.require(NUMBER)))

	child.mount_sync([make_plugin("consumer", setup, requires=(NUMBER,))])
	with pytest.raises(ValueError, match="dependants"):
		await parent.unmount("number")
	await parent.close()
	assert closed == [3]
	assert child.scope._closed


@pytest.mark.parametrize("target", ["kernel", "scope"])
async def test_reentrant_cleanup_fails_without_deadlock_and_can_retry(target):
	kernel = Kernel()
	reenter = True

	def setup(scope):
		async def cleanup():
			if reenter:
				await (kernel if target == "kernel" else scope).close()

		scope.defer(cleanup)

	kernel.mount_sync([make_plugin("resource", setup)])
	with pytest.raises(ExceptionGroup, match="cleanup"):
		await asyncio.wait_for(kernel.close(), timeout=1)
	reenter = False
	await kernel.close()
	assert kernel.scope._closed


async def test_provider_declaration_type_cannot_be_bypassed_by_same_name_key():
	kernel = Kernel()
	wrong = ServiceKey[str]("number", str)
	plugin = make_plugin("invalid", lambda scope: scope.provide(wrong, "wrong"), provides=(NUMBER,))
	with pytest.raises(TypeError, match="number"):
		await kernel.mount([plugin])
	with pytest.raises(LookupError):
		kernel.require(NUMBER)
	await kernel.close()


async def test_consumer_type_conflict_preserves_existing_provider():
	kernel = Kernel()
	kernel.mount_sync([provider()])
	wrong = ServiceKey[str]("number", str)
	with pytest.raises(TypeError, match="number"):
		await kernel.mount([make_plugin("invalid", lambda scope: None, requires=(wrong,))])
	assert kernel.require(NUMBER) == 3
	await kernel.unmount("number")
	await kernel.close()


async def test_cancelled_failed_close_keeps_retryable_effect():
	entered, release = asyncio.Event(), asyncio.Event()
	calls = []

	async def cleanup():
		calls.append(1)
		if len(calls) == 1:
			entered.set()
			await release.wait()
			raise OSError("retry")

	kernel = Kernel()
	kernel.mount_sync([make_plugin("resource", lambda scope: scope.defer(cleanup))])
	first = asyncio.create_task(kernel.close())
	await entered.wait()
	first.cancel()
	with pytest.raises(asyncio.CancelledError):
		await first
	second = asyncio.create_task(kernel.close())
	release.set()
	with pytest.raises(ExceptionGroup):
		await second
	await kernel.close()
	assert calls == [1, 1]


async def test_serial_listener_failure_stops_later_handlers():
	kernel = Kernel()
	calls = []

	def fail(value):
		calls.append("failed")
		raise ValueError("listener")

	kernel.scope.on("event", fail)
	kernel.scope.on("event", lambda value: calls.append("later"))
	with pytest.raises(ValueError, match="listener"):
		await kernel.scope.emit("event")
	assert calls == ["failed"]
	await kernel.close()


async def test_plugin_child_scope_preserves_declared_dependency_boundary():
	kernel = Kernel()
	kernel.mount_sync([provider()])

	def setup(scope):
		child = scope.child()
		with pytest.raises(ValueError, match="Undeclared"):
			child.require(NUMBER)
		child.provide(TEXT, "local")
		assert child.require(TEXT) == "local"

	await kernel.mount([make_plugin("isolated", setup)])
	await kernel.close()


async def test_setup_cannot_reenter_mutation():
	kernel = Kernel()

	def setup(scope):
		with pytest.raises(RuntimeError, match="mutation"):
			kernel.mount_sync([provider()])

	await kernel.mount([make_plugin("isolated", setup)])
	await kernel.close()


async def test_shutdown_rejects_new_children_and_root_resources():
	entered, release = asyncio.Event(), asyncio.Event()
	kernel = Kernel()

	async def cleanup():
		entered.set()
		await release.wait()

	kernel.mount_sync([make_plugin("resource", lambda scope: scope.defer(cleanup))])
	closing = asyncio.create_task(kernel.close())
	await entered.wait()
	with pytest.raises(RuntimeError, match="closing"):
		kernel.child()
	with pytest.raises(RuntimeError, match="closing"):
		kernel.scope.child()
	with pytest.raises(RuntimeError, match="closing"):
		kernel.scope.defer(lambda: None)
	release.set()
	await closing


async def test_quiesce_precedes_consumer_cleanup_and_service_disposal():
	order = []
	kernel = Kernel()

	def setup(scope):
		scope.provide(NUMBER, 3)
		scope.before_close(lambda: order.append("stop workers"))
		scope.defer(lambda: order.append("dispose provider"))

	kernel.mount_sync([make_plugin("provider", setup, provides=(NUMBER,))])
	consumer = kernel.scope.child()
	consumer.require(NUMBER)
	consumer.defer(lambda: order.append(f"close consumer using {consumer.require(NUMBER)}"))
	await kernel.close()
	assert order == ["stop workers", "close consumer using 3", "dispose provider"]


async def test_failed_quiesce_preserves_consumers_and_service_for_retry():
	order = []
	kernel = Kernel()

	def stop():
		order.append("stop")
		if len(order) == 1:
			raise OSError("worker")

	def setup(scope):
		scope.provide(NUMBER, 3)
		scope.before_close(stop)
		scope.defer(lambda: order.append("disposed"))

	kernel.mount_sync([make_plugin("provider", setup, provides=(NUMBER,))])
	consumer = kernel.scope.child()
	with pytest.raises(ExceptionGroup):
		await kernel.close()
	assert not consumer._closed
	assert kernel.require(NUMBER) == 3
	await kernel.close()
	assert order == ["stop", "stop", "disposed"]


async def test_cancelled_quiesce_keeps_one_shared_stop_operation():
	entered, release = asyncio.Event(), asyncio.Event()
	kernel = Kernel()
	calls = []

	async def stop():
		calls.append(1)
		entered.set()
		await release.wait()

	kernel.scope.before_close(stop)
	first = asyncio.create_task(kernel.scope.quiesce())
	await entered.wait()
	first.cancel()
	with pytest.raises(asyncio.CancelledError):
		await first
	second = asyncio.create_task(kernel.close())
	release.set()
	await second
	assert calls == [1]


async def test_quiesce_callback_cannot_close_its_own_scope():
	kernel = Kernel()
	reenter = True

	async def stop():
		if reenter:
			await kernel.scope.close()

	kernel.scope.before_close(stop)
	with pytest.raises(ExceptionGroup):
		await asyncio.wait_for(kernel.close(), timeout=1)
	reenter = False
	await kernel.close()


async def test_local_batch_provider_precedes_consumer_when_shadowing_parent():
	parent = Kernel()
	parent.mount_sync([provider(value=3)])
	child = parent.child()
	consumer = make_plugin(
		"consumer",
		lambda scope: scope.provide(TEXT, str(scope.require(NUMBER))),
		provides=(TEXT,),
		requires=(NUMBER,),
	)
	await child.mount([consumer, provider(value=7)])
	assert child.require(TEXT) == "7"
	assert parent.require(NUMBER) == 3
	await parent.close()


@pytest.mark.parametrize("kind", ["scope", "kernel", "direct_kernel"])
async def test_repeated_closed_children_release_parent_ownership(kind):
	parent = Kernel()
	references = []
	for _ in range(100):
		if kind == "scope":
			child = parent.scope.child()
		elif kind == "kernel":
			child = parent.child()
		else:
			child = Kernel(parent.scope)
		references.append(weakref.ref(child))
		await child.close()
		await child.close()
		del child
	gc.collect()
	assert all(reference() is None for reference in references)
	assert parent.scope._children == []
	assert parent.scope._effects == []
	await parent.close()


async def test_failed_child_close_keeps_parent_retry_ownership():
	parent = Kernel()
	child = parent.scope.child()
	calls = []

	def cleanup():
		calls.append(1)
		if len(calls) == 1:
			raise OSError("retry")

	child.defer(cleanup)
	reference = weakref.ref(child)
	with pytest.raises(ExceptionGroup):
		await child.close()
	del child
	gc.collect()
	assert reference() is not None
	assert len(parent.scope._children) == len(parent.scope._effects) == 1
	await parent.close()
	assert calls == [1, 1]
	assert parent.scope._children == parent.scope._effects == []


async def test_parent_shutdown_snapshot_closes_every_detaching_child():
	parent = Kernel()
	closed = []
	for index in range(10):
		child = Kernel(parent.scope)
		child.scope.defer(lambda value=index: closed.append(value))
	await parent.close()
	assert closed == list(reversed(range(10)))
	assert parent.scope._children == parent.scope._effects == []


async def test_direct_child_creation_after_parent_close_leaves_no_registration():
	parent = Kernel()
	await parent.close()
	with pytest.raises(RuntimeError, match="closed"):
		Kernel(parent.scope)
	assert parent.scope._children == parent.scope._effects == []


async def test_dependency_unlock_reconsiders_earlier_input_before_later_ready_plugin():
	order = []
	kernel = Kernel()
	base = ServiceKey("base")

	def provide(scope):
		order.append("base")
		scope.provide(base, object())

	kernel.mount_sync(
		[
			make_plugin("early", lambda scope: order.append("early"), requires=(base,)),
			make_plugin("base", provide, provides=(base,)),
			make_plugin("late", lambda scope: order.append("late")),
		]
	)
	assert order == ["base", "early", "late"]
	await kernel.close()


async def test_direct_scope_construction_preserves_parent_declared_dependencies():
	kernel = Kernel()
	kernel.mount_sync([provider()])

	def setup(scope):
		child = Scope(scope)
		with pytest.raises(ValueError, match="Undeclared"):
			child.require(NUMBER)
		assert not hasattr(scope, "parent")

	await kernel.mount([make_plugin("isolated", setup)])
	await kernel.close()


async def test_nested_kernel_cannot_expand_its_owners_external_dependencies():
	kernel = Kernel()
	kernel.mount_sync([provider()])

	def setup(scope):
		child = Kernel(scope)
		with pytest.raises(ValueError, match="Undeclared"):
			child.mount_sync([make_plugin("reader", lambda child_scope: None, requires=(NUMBER,))])

	await kernel.mount([make_plugin("isolated", setup)])
	await kernel.close()


async def test_nested_kernel_can_define_and_consume_its_own_interfaces():
	kernel = Kernel()
	seen = []

	def setup(scope):
		child = Kernel(scope)
		child.mount_sync(
			[
				provider(),
				make_plugin("reader", lambda inner: seen.append(inner.require(NUMBER)), requires=(NUMBER,)),
			]
		)

	await kernel.mount([make_plugin("isolated", setup)])
	assert seen == [3]
	await kernel.close()


async def test_direct_child_scope_is_owned_and_its_borrows_protect_providers():
	kernel = Kernel()
	kernel.mount_sync([provider()])
	child = Scope(kernel.scope)
	closed = []
	assert child.require(NUMBER) == 3
	child.defer(lambda: closed.append(child.require(NUMBER)))
	with pytest.raises(ValueError, match="dependants"):
		await kernel.unmount("number")
	await kernel.close()
	assert closed == [3]
	assert child._closed
	assert kernel.scope._children == []


async def test_direct_scope_parent_rejects_construction_after_closure():
	parent = Scope()
	await parent.close()
	with pytest.raises(RuntimeError, match="closed"):
		Scope(parent)
	assert parent._children == []


async def test_rollback_cleanup_can_use_withdrawn_owned_and_declared_services():
	kernel = Kernel()
	cleaned = []

	def base(scope):
		scope.provide(NUMBER, 3)
		scope.defer(lambda: cleaned.append(("base", scope.require(NUMBER))))

	def consumer(scope):
		scope.provide(TEXT, "value")
		scope.defer(lambda: cleaned.append((scope.require(TEXT), scope.require(NUMBER))))
		raise ValueError("setup failed")

	with pytest.raises(ValueError, match="setup failed"):
		await kernel.mount(
			[
				make_plugin("base", base, provides=(NUMBER,)),
				make_plugin("consumer", consumer, provides=(TEXT,), requires=(NUMBER,)),
			]
		)
	assert cleaned == [("value", 3), ("base", 3)]
	with pytest.raises(LookupError):
		kernel.require(NUMBER)
	with pytest.raises(LookupError):
		kernel.require(TEXT)
	await kernel.close()


async def test_failed_rollback_keeps_declared_service_snapshot_until_retry():
	kernel = Kernel()
	calls = []
	owner = []

	def setup(scope):
		owner.append(scope)
		scope.provide(NUMBER, 3)

		def cleanup():
			calls.append(scope.require(NUMBER))
			if len(calls) == 1:
				raise OSError("cleanup failed")

		scope.defer(cleanup)
		raise ValueError("setup failed")

	with pytest.raises(ExceptionGroup):
		await kernel.mount([make_plugin("resource", setup, provides=(NUMBER,))])
	with pytest.raises(LookupError):
		kernel.require(NUMBER)
	await kernel.close()
	assert calls == [3, 3]
	assert owner[0]._retained == {}


async def test_failed_rollback_retains_borrow_until_cleanup_retry_succeeds():
	kernel = Kernel()
	key = ServiceKey[list[str]]("rollback.journal", list)
	journal, attempts = [], []

	def provide(scope):
		scope.provide(key, journal)
		scope.defer(lambda: journal.append("provider:close"))

	def consume(scope):
		scope.require(key)

		async def cleanup():
			attempts.append(1)
			if len(attempts) == 1:
				raise OSError("flush unavailable")
			scope.require(key).append("consumer:close")

		scope.defer(cleanup)
		raise OSError("setup interrupted")

	await kernel.mount((make_plugin("provider", provide, provides=(key,)),))
	with pytest.raises(ExceptionGroup, match="Activation and rollback failed"):
		await kernel.mount((make_plugin("consumer", consume, requires=(key,)),))
	with pytest.raises(ValueError, match="dependants"):
		await kernel.unmount("provider")
	assert journal == []
	await kernel.close()
	assert journal == ["consumer:close", "provider:close"]
	assert len(attempts) == 2
