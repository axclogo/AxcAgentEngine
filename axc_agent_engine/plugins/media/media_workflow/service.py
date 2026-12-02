"""Finite durable media steps; no model loop or automatic paid replay. 有限持久媒体步骤，无模型循环或收费重放。"""

import asyncio
from dataclasses import dataclass
from uuid import uuid4

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.plugins.media.media_generation.contracts import GenerationPort, GenerationRequest
from axc_agent_engine.plugins.media.media_processing.contracts import MediaTransformPort, ProcessingPort

from .contracts import RecipeRun, StepReceipt
from .execution import execute, expected_outputs, input_paths, resolve


@dataclass(frozen=True)
class RecipeServices:
	generation: GenerationPort
	processing: ProcessingPort
	transforms: MediaTransformPort


class MediaWorkflow:
	def __init__(self, store, services):
		self._store, self._services = store, services
		self._gate, self._active, self._closed = asyncio.Lock(), None, False

	def _admit(self):
		if self._closed:
			raise RuntimeError("Media workflow service is closed")

	def save_recipe(self, recipe, expected_revision):
		self._admit()
		return self._store.save_recipe(recipe, expected_revision)

	def read_recipe(self, recipe_id, revision=None):
		return self._store.read_recipe(recipe_id, revision)

	def start(self, recipe, inputs):
		self._admit()
		if self.read_recipe(recipe.recipe.id, recipe.number) != recipe:
			raise ValueError("Recipe must match a saved immutable revision")
		if set(inputs) != set(recipe.recipe.inputs):
			raise ValueError("Recipe inputs must match declared slots exactly")
		return self._store.write(RecipeRun(id=uuid4().hex, revision=1, recipe=recipe, inputs=inputs, status="ready"), 0)

	def read(self, run_id):
		return self._store.read(run_id)

	def _change(self, record, **changes):
		updated = RecipeRun.model_validate({**record.model_dump(), **changes, "revision": record.revision + 1})
		return self._store.write(updated, record.revision)

	def _step(self, record):
		return next(step for step in record.recipe.recipe.ordered_steps() if step.id not in record.completed)

	def pending_request(self, run_id):
		record = self.read(run_id)
		if record.status != "awaiting_authorization":
			raise StateConflictError("Run is not awaiting generation authorization")
		return resolve(self._step(record).arguments, record)

	def bind_job(self, run_id, job_id):
		self._admit()
		record = self.read(run_id)
		request = GenerationRequest.model_validate(self.pending_request(run_id))
		job = self._services.generation.read(job_id)
		if job.request != request or job.status in ("failed", "cancelled", "cancel_pending"):
			raise ValueError("Authorized job must match the exact resolved generation request")
		if self._step(record).id in record.jobs:
			raise StateConflictError("A bound generation job cannot be replaced; create a new run")
		return self._change(record, status="ready", jobs={**record.jobs, self._step(record).id: job_id})

	async def _hashes(self, paths):
		return {path: (await self._services.processing.probe(path)).sha256 for path in sorted(paths)}

	async def _verify_completed(self, record):
		for receipt in record.completed.values():
			if await self._hashes(receipt.outputs) != receipt.hashes:
				raise StateConflictError("A completed workflow output changed; create a new run")

	async def advance(self, run_id):
		return await self._run(run_id, lambda: self._advance(run_id))

	async def _advance(self, run_id):
		record = self.read(run_id)
		if record.status in ("succeeded", "failed", "cancelled", "awaiting_authorization"):
			return record
		if record.status == "cancelling":
			raise StateConflictError("Finish cancelling the original workflow")
		step = self._step(record)
		if record.status == "running" and step.operation != "generate":
			raise StateConflictError("Local step outcome is unknown; host reconciliation or retry is required")
		await self._verify_completed(record)
		args = resolve(step.arguments, record)
		if step.operation == "generate" and step.id not in record.jobs:
			GenerationRequest.model_validate(args)
			return self._change(record, status="awaiting_authorization", current_step=step.id)
		hashes = await self._hashes(input_paths(step.operation, args))
		if record.status == "running" and hashes != record.input_hashes:
			raise StateConflictError("Workflow inputs changed during an unresolved operation")
		record = self._change(record, status="running", current_step=step.id, input_hashes=hashes)
		if step.operation == "generate":
			return await self._generate(record, step)
		infos = await execute(step, args, self._services)
		return self._finish(record, tuple(info.path for info in infos), {info.path: info.sha256 for info in infos})

	async def _generate(self, record, step):
		job = self._services.generation.read(record.jobs[step.id])
		if job.status == "authorized":
			job = await self._services.generation.submit(job.id)
		elif job.status not in ("succeeded", "failed", "cancelled"):
			job = await self._services.generation.refresh(job.id)
		if job.status in ("failed", "cancelled"):
			self._change(record, status="failed", error=f"Generation {job.id}: {job.status}")
			raise StateConflictError(f"Workflow generation {job.status}")
		if job.status != "succeeded":
			return self._change(record, status="ready")
		return self._finish(record, job.result.outputs, await self._hashes(job.result.outputs))

	def _finish(self, record, outputs, hashes):
		completed = {**record.completed, record.current_step: StepReceipt(outputs=outputs, hashes=hashes)}
		status = "succeeded" if len(completed) == len(record.recipe.recipe.steps) else "ready"
		return self._change(record, completed=completed, status=status, current_step=None, input_hashes={})

	async def reconcile(self, run_id, outputs):
		return await self._run(run_id, lambda: self._reconcile(run_id, outputs))

	async def _reconcile(self, run_id, outputs):
		record = self.read(run_id)
		if record.status != "running":
			raise StateConflictError("Only an uncertain local operation accepts a host receipt")
		step = self._step(record)
		if record.status != "running" or step.operation == "generate":
			raise StateConflictError("Only an uncertain local operation accepts a host receipt")
		args = resolve(step.arguments, record)
		expected = tuple(
			[(await self._services.processing.probe(path)).path for path in expected_outputs(step.operation, args)]
		)
		actual = tuple([(await self._services.processing.probe(path)).path for path in outputs])
		if actual != expected:
			raise ValueError("Receipt outputs do not match the planned local operation")
		return self._finish(record, actual, await self._hashes(actual))

	async def retry(self, run_id):
		return await self._run(run_id, lambda: self._retry(run_id))

	async def _retry(self, run_id):
		record = self.read(run_id)
		if record.status != "running":
			raise StateConflictError("Only an interrupted local step can be retried")
		step = self._step(record)
		if record.status != "running" or step.operation == "generate":
			raise StateConflictError("Only an interrupted local step can be retried")
		args = resolve(step.arguments, record)
		if await self._hashes(input_paths(step.operation, args)) != record.input_hashes:
			raise StateConflictError("Pinned local operation inputs changed")
		infos = await execute(step, args, self._services)
		return self._finish(record, tuple(info.path for info in infos), {info.path: info.sha256 for info in infos})

	async def cancel(self, run_id):
		await self._interrupt(run_id)
		return await self._run(run_id, lambda: self._cancel(run_id))

	async def _cancel(self, run_id):
		record = self.read(run_id)
		if record.status in ("succeeded", "cancelled"):
			return record
		record = self._change(record, status="cancelling")
		for job_id in record.jobs.values():
			job = await self._services.generation.cancel(job_id)
			if job.status not in ("succeeded", "failed", "cancelled"):
				return record
		return self._change(record, status="cancelled")

	async def _run(self, run_id, operation):
		async with self._gate:
			self._admit()
			task = asyncio.create_task(operation())
			self._active = (run_id, task)
			try:
				return await task
			finally:
				self._active = None

	async def _interrupt(self, run_id):
		if self._active is None or self._active[0] != run_id:
			return
		self._active[1].cancel()
		try:
			await self._active[1]
		except asyncio.CancelledError:
			if asyncio.current_task().cancelling():
				raise

	async def close(self):
		self._closed = True
		if self._active is not None:
			await self._interrupt(self._active[0])
		async with self._gate:
			pass
