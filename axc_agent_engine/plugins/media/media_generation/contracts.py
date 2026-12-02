"""Generation providers, durable jobs and cost receipts. 生成供应商、持久作业与费用回执契约。"""

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from axc_agent_engine.kernel import ServiceKey


class GenerationRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
	provider: str = Field(min_length=1)
	model: str = Field(min_length=1)
	kind: Literal["text", "image", "video", "audio", "transcript", "depth", "mesh"]
	prompt: str = Field(min_length=1)
	references: tuple[str, ...] = ()
	parameters: dict[str, JsonValue] = Field(default_factory=dict)
	operation: Literal[
		"generate",
		"inpaint",
		"outpaint",
		"upscale",
		"erase_subtitles",
		"erase_watermark",
		"anonymize",
		"transcribe",
		"translate",
		"speech",
		"depth",
		"multiview",
		"prompt_optimize",
	] = "generate"
	reference_roles: dict[str, tuple[int, ...]] = Field(default_factory=dict)

	@model_validator(mode="after")
	def roles(self):
		if any(
			index < 0 or index >= len(self.references) for indices in self.reference_roles.values() for index in indices
		):
			raise ValueError("Generation reference role indexes a missing reference")
		return self


class Quote(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	currency: str = Field(min_length=1)
	maximum_cost: int = Field(ge=0, strict=True)
	expires_at: float = Field(gt=0, allow_inf_nan=False)


class GenerationResult(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	remote_id: str = Field(min_length=1)
	status: Literal["running", "succeeded", "failed", "cancelled"]
	outputs: tuple[str, ...] = ()
	charged_cost: int = Field(default=0, ge=0, strict=True)
	error: str = ""


class GenerationJob(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str = Field(min_length=1)
	revision: int = Field(ge=1)
	request: GenerationRequest
	quote: Quote
	status: Literal["authorized", "submitting", "running", "cancel_pending", "succeeded", "failed", "cancelled"]
	result: GenerationResult | None = None


class GenerationObservation(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	job: GenerationJob
	receipt: GenerationResult | None


class GenerationProposal(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	request: GenerationRequest
	quote: Quote


class GenerationBatch(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str
	job_ids: tuple[str, ...]


@runtime_checkable
class GenerationProvider(Protocol):
	async def quote(self, request: GenerationRequest) -> Quote: ...
	async def submit(self, request: GenerationRequest, idempotency_key: str, quote: Quote) -> GenerationResult: ...
	async def lookup(self, idempotency_key: str) -> GenerationResult | None: ...
	async def cancel(self, idempotency_key: str) -> GenerationResult: ...


@runtime_checkable
class GenerationPort(Protocol):
	def read(self, job_id: str) -> GenerationJob: ...
	async def inspect(self, job_id: str) -> GenerationObservation: ...
	async def submit(self, job_id: str) -> GenerationJob: ...
	async def refresh(self, job_id: str) -> GenerationJob: ...
	async def cancel(self, job_id: str) -> GenerationJob: ...


GENERATION = ServiceKey[GenerationPort]("media.generation.v1", GenerationPort)


@runtime_checkable
class GenerationBatchPort(Protocol):
	async def propose(self, request: GenerationRequest) -> GenerationProposal: ...
	def read_batch(self, batch_id: str) -> tuple[GenerationJob, ...]: ...
	async def advance_batch(self, batch_id: str) -> tuple[GenerationJob, ...]: ...
	async def cancel_batch(self, batch_id: str) -> tuple[GenerationJob, ...]: ...


GENERATION_BATCHES = ServiceKey[GenerationBatchPort]("media.generation.batches.v1", GenerationBatchPort)
