"""Cancel provider waits through public host resources. 通过公开宿主资源取消供应商等待。"""

import asyncio
import sqlite3
import time

import pytest

from axc_agent_engine.host import StateConflictError, create_host
from axc_agent_engine.plugins.media.media_generation.host import (
	GENERATION,
	GenerationRequest,
	GenerationResult,
	GenerationService,
	Quote,
	SQLiteJobStore,
	generation_plugin,
)

REQUEST = GenerationRequest(provider="waiting", model="fixture", kind="video", prompt="test cancellation")


class WaitingProvider:
	def __init__(self):
		self.entered, self.release = asyncio.Event(), asyncio.Event()
		self.cancel_entered, self.local_stopped = asyncio.Event(), asyncio.Event()
		self.submissions = 0
		self.receipt = None

	async def quote(self, request):
		return Quote(currency="test", maximum_cost=100, expires_at=time.time() + 60)

	async def submit(self, request, idempotency_key, quote):
		self.submissions += 1
		self.entered.set()
		try:
			await self.release.wait()
			return GenerationResult(remote_id=idempotency_key, status="running")
		finally:
			self.local_stopped.set()

	async def lookup(self, idempotency_key):
		return self.receipt

	async def cancel(self, idempotency_key):
		self.cancel_entered.set()
		self.receipt = GenerationResult(remote_id=idempotency_key, status="cancelled", charged_cost=7)
		return self.receipt


async def test_cancel_interrupts_submission_before_its_receipt(tmp_path):
	provider = WaitingProvider()
	store = SQLiteJobStore(tmp_path / "jobs.db")
	service = GenerationService(store, {"waiting": provider}, budget=100, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	port = host.capabilities.require(GENERATION)
	job = await service.authorize(REQUEST)
	operation = asyncio.create_task(port.submit(job.id))
	cancellation = None
	try:
		await provider.entered.wait()
		cancellation = asyncio.create_task(port.cancel(job.id))
		async with asyncio.timeout(0.3):
			await provider.cancel_entered.wait()
		result = await cancellation
		assert provider.local_stopped.is_set()
		with pytest.raises(asyncio.CancelledError):
			await operation
		assert result.status == "cancelled" and result.result.charged_cost == 7
		assert service.read(job.id) == result and provider.submissions == 1
	finally:
		provider.release.set()
		await asyncio.gather(operation, *([cancellation] if cancellation else []), return_exceptions=True)
		await host.close()
		store.close()


async def test_unknown_remote_cancellation_retains_budget_across_reopen(tmp_path):
	class UnknownProvider(WaitingProvider):
		async def cancel(self, idempotency_key):
			self.cancel_entered.set()
			raise RuntimeError("Provider has not located the submission yet")

	provider = UnknownProvider()
	path = tmp_path / "jobs.db"
	store = SQLiteJobStore(path)
	service = GenerationService(store, {"waiting": provider}, budget=100, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	port = host.capabilities.require(GENERATION)
	job = await service.authorize(REQUEST)
	operation = asyncio.create_task(port.submit(job.id))
	try:
		await provider.entered.wait()
		with pytest.raises(RuntimeError, match="not located"):
			await port.cancel(job.id)
		with pytest.raises(asyncio.CancelledError):
			await operation
		assert provider.local_stopped.is_set() and port.read(job.id).result is None
		assert port.read(job.id).status == "cancel_pending"
	finally:
		provider.release.set()
		await asyncio.gather(operation, return_exceptions=True)
		await host.close()
		store.close()
	store = SQLiteJobStore(path)
	service = GenerationService(store, {"waiting": provider}, budget=100, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	try:
		port = host.capabilities.require(GENERATION)
		assert port.read(job.id).status == "cancel_pending"
		with pytest.raises(StateConflictError, match="budget"):
			await service.authorize(REQUEST)
		with pytest.raises(StateConflictError, match="refresh"):
			await port.submit(job.id)
		provider.receipt = GenerationResult(remote_id=job.id, status="cancelled", charged_cost=7)
		assert (await port.refresh(job.id)).result.charged_cost == 7
		assert provider.submissions == 1
	finally:
		await host.close()
		store.close()


async def test_concurrent_cancel_waiters_keep_one_remote_request(tmp_path):
	class SlowCancellation(WaitingProvider):
		async def cancel(self, idempotency_key):
			self.cancel_entered.set()
			self.cancel_count += 1
			await self.cancel_release.wait()
			return await super().cancel(idempotency_key)

	provider = SlowCancellation()
	provider.cancel_count, provider.cancel_release = 0, asyncio.Event()
	store = SQLiteJobStore(tmp_path / "jobs.db")
	service = GenerationService(store, {"waiting": provider}, budget=100, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	port = host.capabilities.require(GENERATION)
	job = await service.authorize(REQUEST)
	operation = asyncio.create_task(port.submit(job.id))
	waiters = []
	try:
		await provider.entered.wait()
		waiters.append(asyncio.create_task(port.cancel(job.id)))
		await provider.cancel_entered.wait()
		waiters.append(asyncio.create_task(port.cancel(job.id)))
		waiters[0].cancel()
		await asyncio.sleep(0)
		waiters[0].cancel()
		assert port.read(job.id).status == "cancel_pending" and provider.local_stopped.is_set()
		provider.cancel_release.set()
		results = await asyncio.gather(*waiters, return_exceptions=True)
		assert isinstance(results[0], asyncio.CancelledError) and results[1].status == "cancelled"
		assert provider.cancel_count == 1
		with pytest.raises(asyncio.CancelledError):
			await operation
	finally:
		provider.release.set()
		provider.cancel_release.set()
		await asyncio.gather(operation, *waiters, return_exceptions=True)
		await host.close()
		store.close()


@pytest.mark.parametrize("receipt_status", ["running", "cancelled"])
async def test_cancel_interrupts_refresh_without_claiming_unconfirmed_stop(tmp_path, receipt_status):
	class PollingProvider(WaitingProvider):
		async def lookup(self, idempotency_key):
			self.entered.set()
			try:
				await self.release.wait()
			finally:
				self.local_stopped.set()

		async def cancel(self, idempotency_key):
			return GenerationResult(remote_id=idempotency_key, status=receipt_status, charged_cost=7)

	provider = PollingProvider()
	provider.release.set()
	store = SQLiteJobStore(tmp_path / "jobs.db")
	service = GenerationService(store, {"waiting": provider}, budget=100, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	port = host.capabilities.require(GENERATION)
	job = await service.authorize(REQUEST)
	await port.submit(job.id)
	provider.entered.clear()
	provider.local_stopped.clear()
	provider.release.clear()
	operation = asyncio.create_task(port.refresh(job.id))
	try:
		await provider.entered.wait()
		result = await port.cancel(job.id)
		assert result.status == ("cancel_pending" if receipt_status == "running" else "cancelled")
		assert result.result.charged_cost == 7 and provider.local_stopped.is_set()
		with pytest.raises(asyncio.CancelledError):
			await operation
	finally:
		provider.release.set()
		await asyncio.gather(operation, return_exceptions=True)
		await host.close()
		store.close()


async def test_batch_stops_before_submitting_next_job_when_active_job_is_cancelled(tmp_path):
	provider = WaitingProvider()
	store = SQLiteJobStore(tmp_path / "jobs.db")
	service = GenerationService(store, {"waiting": provider}, budget=200, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	batch = service.authorize_batch((await service.propose(REQUEST),) * 2)
	operation = asyncio.create_task(service.advance_batch(batch.id))
	try:
		await provider.entered.wait()
		await host.capabilities.require(GENERATION).cancel(batch.job_ids[0])
		with pytest.raises(asyncio.CancelledError):
			await operation
		assert [job.status for job in service.read_batch(batch.id)] == ["cancelled", "authorized"]
		assert provider.submissions == 1
	finally:
		provider.release.set()
		await asyncio.gather(operation, return_exceptions=True)
		await host.close()
		store.close()


async def test_local_cleanup_failure_still_requests_remote_stop(tmp_path):
	class FailingCleanup(WaitingProvider):
		async def submit(self, request, idempotency_key, quote):
			try:
				return await super().submit(request, idempotency_key, quote)
			finally:
				raise RuntimeError("Local request cleanup failed")

	provider = FailingCleanup()
	store = SQLiteJobStore(tmp_path / "jobs.db")
	service = GenerationService(store, {"waiting": provider}, budget=100, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	port = host.capabilities.require(GENERATION)
	job = await service.authorize(REQUEST)
	operation = asyncio.create_task(port.submit(job.id))
	try:
		await provider.entered.wait()
		with pytest.raises(RuntimeError, match="Local request cleanup"):
			await port.cancel(job.id)
		with pytest.raises(RuntimeError, match="Local request cleanup"):
			await operation
		assert provider.cancel_entered.is_set() and port.read(job.id).status == "cancelled"
	finally:
		provider.release.set()
		await asyncio.gather(operation, return_exceptions=True)
		await host.close()
		store.close()


async def test_failed_cancellation_intent_write_does_not_block_stopping(tmp_path):
	class FailingStore(SQLiteJobStore):
		def update(self, job, expected_revision):
			if job.status == "cancel_pending":
				raise sqlite3.OperationalError("Cancellation intent write failed")
			return super().update(job, expected_revision)

	provider = WaitingProvider()
	store = FailingStore(tmp_path / "jobs.db")
	service = GenerationService(store, {"waiting": provider}, budget=100, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	port = host.capabilities.require(GENERATION)
	job = await service.authorize(REQUEST)
	operation = asyncio.create_task(port.submit(job.id))
	try:
		await provider.entered.wait()
		with pytest.raises(sqlite3.OperationalError, match="intent write failed"):
			await port.cancel(job.id)
		with pytest.raises(asyncio.CancelledError):
			await operation
		assert provider.local_stopped.is_set() and provider.cancel_entered.is_set()
		assert port.read(job.id).status == "cancelled" and port.read(job.id).result.charged_cost == 7
	finally:
		provider.release.set()
		await asyncio.gather(operation, return_exceptions=True)
		await host.close()
		store.close()


async def test_submission_receipt_arriving_with_cancel_keeps_current_revision(tmp_path):
	provider = WaitingProvider()
	store = SQLiteJobStore(tmp_path / "jobs.db")
	service = GenerationService(store, {"waiting": provider}, budget=100, currency="test")
	host = create_host(runtime_plugins=(generation_plugin(service),))
	port = host.capabilities.require(GENERATION)
	job = await service.authorize(REQUEST)
	operation = asyncio.create_task(port.submit(job.id))
	cancellation = None
	try:
		await provider.entered.wait()
		cancellation = asyncio.create_task(port.cancel(job.id))
		provider.release.set()
		result = await cancellation
		await asyncio.gather(operation, return_exceptions=True)
		assert result.status == "cancelled" and result.result.charged_cost == 7
		assert result == port.read(job.id) and provider.submissions == 1
	finally:
		provider.release.set()
		await asyncio.gather(operation, *([cancellation] if cancellation else []), return_exceptions=True)
		await host.close()
		store.close()
