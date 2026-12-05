"""Budget, uncertain writes, cancellation and persisted receipts. 预算、未知写入、取消及持久回执。"""

import asyncio

import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.plugins.media.media_generation.host import (
	GenerationJob,
	GenerationObservation,
	GenerationProvider,
	GenerationRequest,
	GenerationService,
	Quote,
	SQLiteJobStore,
)
from tests.video_workstation.conftest import FixtureProvider

REQUEST = GenerationRequest(provider="fixture", model="fixture", kind="video", prompt="blue")


async def test_unknown_write_survives_restart_and_is_never_resubmitted(media_root):
	path = media_root / "jobs.db"
	store = SQLiteJobStore(path)
	provider: GenerationProvider = FixtureProvider(media_root, uncertain=True)
	service = GenerationService(store, {"fixture": provider}, budget=100, currency="test")
	job: GenerationJob = await service.authorize(REQUEST)
	with pytest.raises(TimeoutError):
		await service.submit(job.id)
	assert service.read(job.id).status == "submitting"
	assert isinstance(job.quote, Quote)
	observation: GenerationObservation = await service.inspect(job.id)
	assert observation.receipt.status == "succeeded"
	assert service.read(job.id).revision == observation.job.revision
	with pytest.raises(StateConflictError, match="budget"):
		await service.authorize(REQUEST)
	with pytest.raises(StateConflictError, match="refresh"):
		await service.submit(job.id)
	assert provider.submissions == 1
	store.close()
	store = SQLiteJobStore(path)
	try:
		service = GenerationService(store, {"fixture": FixtureProvider(media_root)}, budget=100, currency="test")
		settled = await service.refresh(job.id)
		assert settled.status == "succeeded" and settled.result.charged_cost == 80
		assert service.read(job.id) == settled
		assert (media_root / f"generated-{job.id}.mp4").exists()
	finally:
		store.close()


async def test_cancellation_settles_receipts_and_budget(media_root):
	store = SQLiteJobStore(media_root / "jobs.db")
	provider = FixtureProvider(media_root, running=True)
	service = GenerationService(store, {"fixture": provider}, budget=180, currency="test")
	try:
		first = await service.authorize(REQUEST)
		assert (await service.cancel(first.id)).status == "cancelled"
		job: GenerationJob = await service.authorize(REQUEST)
		assert (await service.submit(job.id)).status == "running"
		settled = await service.cancel(job.id)
		assert settled.status == "cancelled" and settled.result.charged_cost == 80
		assert (await service.authorize(REQUEST)).status == "authorized"
		with pytest.raises(StateConflictError, match="budget"):
			await service.authorize(REQUEST)
	finally:
		store.close()


async def test_cancelled_network_await_keeps_unknown_receipt(tmp_path):
	entered = asyncio.Event()

	class WaitingProvider(FixtureProvider):
		async def submit(self, request, idempotency_key, quote):
			entered.set()
			await asyncio.Future()

	store = SQLiteJobStore(tmp_path / "jobs.db")
	service = GenerationService(store, {"fixture": WaitingProvider(tmp_path)}, budget=100, currency="test")
	try:
		job: GenerationJob = await service.authorize(REQUEST)
		operation = asyncio.create_task(service.submit(job.id))
		await entered.wait()
		operation.cancel()
		with pytest.raises(asyncio.CancelledError):
			await operation
		assert service.read(job.id).status == "submitting"
		with pytest.raises(StateConflictError, match="conclusive"):
			await service.refresh(job.id)
		with pytest.raises(StateConflictError, match="budget"):
			await service.authorize(REQUEST)
	finally:
		store.close()


async def test_overcharge_is_preserved_and_currency_cannot_change(media_root):
	class OverchargingProvider(FixtureProvider):
		async def submit(self, request, idempotency_key, quote):
			result = await super().submit(request, idempotency_key, quote)
			return result.model_copy(update={"charged_cost": 150})

	store = SQLiteJobStore(media_root / "jobs.db")
	service = GenerationService(store, {"fixture": OverchargingProvider(media_root)}, budget=200, currency="test")
	try:
		job: GenerationJob = await service.authorize(REQUEST)
		with pytest.raises(ValueError, match="exceeded"):
			await service.submit(job.id)
		assert service.read(job.id).result.charged_cost == 150
		with pytest.raises(StateConflictError, match="budget"):
			await service.authorize(REQUEST)
		with pytest.raises(ValueError, match="currency"):
			GenerationService(store, {}, budget=200, currency="different")
	finally:
		store.close()


async def test_atomic_reservations_across_connections(tmp_path):
	first, second = (SQLiteJobStore(tmp_path / "jobs.db") for _ in range(2))
	try:
		services = [
			GenerationService(store, {"fixture": FixtureProvider(tmp_path)}, budget=100, currency="test")
			for store in (first, second)
		]
		results = await asyncio.gather(*(service.authorize(REQUEST) for service in services), return_exceptions=True)
		assert sum(isinstance(item, StateConflictError) for item in results) == 1
	finally:
		first.close()
		second.close()
