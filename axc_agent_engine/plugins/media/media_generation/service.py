"""Explicit budget authority with no replay of uncertain submissions. 显式预算授权，不重放结果未知的提交。"""

import asyncio
import sqlite3
import time
from uuid import uuid4

from axc_agent_engine.extensions.errors import StateConflictError

from .contracts import (
	GenerationBatch,
	GenerationJob,
	GenerationObservation,
	GenerationProposal,
	GenerationProvider,
	GenerationRequest,
	GenerationResult,
)
from .store import SQLiteJobStore

TERMINAL = frozenset(("succeeded", "failed", "cancelled"))


class GenerationService:
	def __init__(self, store: SQLiteJobStore, providers: dict[str, GenerationProvider], *, budget: int, currency: str):
		if type(budget) is not int or budget < 0 or not currency:
			raise ValueError("A nonnegative integer budget and explicit currency are required")
		self._store, self._providers = store, dict(providers)
		self._budget, self._currency = budget, currency
		store.bind_currency(currency)
		self._requests: dict[str, asyncio.Task] = {}
		self._cancellations: dict[str, asyncio.Task] = {}

	async def authorize(self, request: GenerationRequest) -> GenerationJob:
		"""Host-only approval reserves an upper-bound quote. 仅宿主可批准并预留最高报价。"""
		proposal = await self.propose(request)
		batch = self.authorize_batch((proposal,))
		return self.read(batch.job_ids[0])

	async def propose(self, request: GenerationRequest) -> GenerationProposal:
		request = GenerationRequest.model_validate(request.model_dump())

		quote = await self._providers[request.provider].quote(request)
		if quote.currency != self._currency or quote.expires_at <= time.time():
			raise ValueError("Quote currency mismatch or expired quote")
		return GenerationProposal(request=request, quote=quote)

	def authorize_batch(self, proposals: tuple[GenerationProposal, ...]) -> GenerationBatch:
		"""Host approves the exact reviewed batch atomically. 宿主原子批准已审阅的精确批次。"""
		if not proposals:
			raise ValueError("A generation batch cannot be empty")
		jobs = []
		for value in proposals:
			proposal = GenerationProposal.model_validate(value.model_dump())
			if proposal.request.provider not in self._providers:
				raise ValueError("Unknown generation provider")
			if proposal.quote.currency != self._currency or proposal.quote.expires_at <= time.time():
				raise ValueError("Quote currency mismatch or expired quote")
			jobs.append(
				GenerationJob(
					id=uuid4().hex, revision=1, request=proposal.request, quote=proposal.quote, status="authorized"
				)
			)
		batch = GenerationBatch(id=uuid4().hex, job_ids=tuple(job.id for job in jobs))
		self._store.reserve_batch(tuple(jobs), self._budget, batch)
		return batch

	def read_batch(self, batch_id: str) -> tuple[GenerationJob, ...]:
		return tuple(self.read(job_id) for job_id in self._store.read_batch(batch_id).job_ids)

	async def advance_batch(self, batch_id: str) -> tuple[GenerationJob, ...]:
		for job in self.read_batch(batch_id):
			if job.status == "authorized":
				await self.submit(job.id)
			elif job.status not in TERMINAL:
				await self.refresh(job.id)
		return self.read_batch(batch_id)

	async def cancel_batch(self, batch_id: str) -> tuple[GenerationJob, ...]:
		for job in self.read_batch(batch_id):
			await self.cancel(job.id)
		return self.read_batch(batch_id)

	def read(self, job_id: str) -> GenerationJob:
		return self._store.read(job_id)

	async def inspect(self, job_id: str) -> GenerationObservation:
		job = self.read(job_id)
		receipt = await self._providers[job.request.provider].lookup(job.id)
		return GenerationObservation(job=job, receipt=receipt)

	def _change(self, job: GenerationJob, **changes) -> GenerationJob:
		updated = GenerationJob.model_validate({**job.model_dump(), **changes, "revision": job.revision + 1})
		return self._store.update(updated, job.revision)

	def _record(self, job: GenerationJob, result: GenerationResult) -> GenerationJob:
		if job.result is not None and result.remote_id != job.result.remote_id:
			raise ValueError("Provider returned a different remote job for the same idempotency key")
		if job.result is not None and result.charged_cost < job.result.charged_cost:
			raise ValueError("Cumulative generation charges cannot decrease")
		if result.status == "succeeded" and not result.outputs:
			raise ValueError("Successful generation must return output references")
		status: str = result.status
		if job.status == "cancel_pending" and status == "running":
			status = "cancel_pending"
		updated = self._change(job, status=status, result=result.model_dump())
		if result.charged_cost > job.quote.maximum_cost:
			raise ValueError(f"Provider exceeded authorized quote; actual charge retained for job {job.id}")
		return updated

	async def submit(self, job_id: str) -> GenerationJob:
		job = self.read(job_id)
		if job.status != "authorized":
			raise StateConflictError(f"Job is {job.status}; refresh it instead of submitting again")
		if job.quote.expires_at <= time.time():
			raise ValueError("Authorization expired; cancel and authorize a new quote")
		job = self._change(job, status="submitting")
		return await self._request(
			job, lambda: self._providers[job.request.provider].submit(job.request, job.id, job.quote)
		)

	async def refresh(self, job_id: str) -> GenerationJob:
		job = self.read(job_id)
		if job.status in TERMINAL or job.status == "authorized":
			return job
		return await self._request(job, lambda: self._providers[job.request.provider].lookup(job.id))

	async def _request(self, job, operation):
		if job.id in self._requests or job.id in self._cancellations:
			raise StateConflictError("A generation operation is already active for this job")
		task = asyncio.create_task(self._receive(job.id, operation))
		self._requests[job.id] = task
		try:
			return await task
		finally:
			self._requests.pop(job.id, None)

	async def _receive(self, job_id, operation):
		result = await operation()
		if result is None:
			raise StateConflictError("Provider has no conclusive receipt; reservation remains held; do not resubmit")
		return self._record(self.read(job_id), result)

	async def cancel(self, job_id: str) -> GenerationJob:
		task = self._cancellations.get(job_id)
		if task is None:
			job = self.read(job_id)
			if job.status in TERMINAL:
				return job
			if job.status == "authorized":
				return self._change(job, status="cancelled")
			task = asyncio.create_task(self._cancel(job))
			self._cancellations[job_id] = task
		cancelled = False
		try:
			while not task.done():
				try:
					await asyncio.shield(task)
				except asyncio.CancelledError:
					cancelled = True
			result = task.result()
			if cancelled:
				raise asyncio.CancelledError
			return result
		finally:
			self._cancellations.pop(job_id, None)

	async def _cancel(self, job):
		errors: list[BaseException] = []
		current = self.read(job.id)
		if current.status in TERMINAL:
			return current
		try:
			self._change(current, status="cancel_pending")
		except sqlite3.Error as error:
			errors.append(error)
		active = self._requests.get(job.id)
		if active is not None:
			active.cancel()
			outcome = (await asyncio.gather(active, return_exceptions=True))[0]
			if isinstance(outcome, BaseException) and not isinstance(outcome, asyncio.CancelledError):
				errors.append(outcome)
		outcome = (await asyncio.gather(self._cancel_remote(job), return_exceptions=True))[0]
		if isinstance(outcome, BaseException):
			errors.append(outcome)
		if len(errors) == 1:
			raise errors[0]
		if errors:
			raise BaseExceptionGroup("Generation cancellation failed", errors)
		return outcome

	async def _cancel_remote(self, job):
		current = self.read(job.id)
		if current.status in TERMINAL:
			return current
		return await self._receive(job.id, lambda: self._providers[job.request.provider].cancel(job.id))
