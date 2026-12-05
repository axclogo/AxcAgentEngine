"""Versioned media recipes and durable run receipts. 版本化媒体配方与持久执行回执。"""

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from axc_agent_engine.kernel import ServiceKey


class RecipeModel(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)


class RecipeStep(RecipeModel):
	id: str = Field(min_length=1)
	operation: Literal[
		"generate", "render", "thumbnail", "extract_audio", "image", "preview", "contact_sheet", "captions"
	]
	arguments: dict[str, JsonValue]
	depends_on: tuple[str, ...] = ()


def references(value):
	if isinstance(value, dict):
		if "$step" in value or "$input" in value:
			yield value
		else:
			for item in value.values():
				yield from references(item)
	elif isinstance(value, list):
		for item in value:
			yield from references(item)


class MediaRecipe(RecipeModel):
	id: str = Field(min_length=1)
	title: str = Field(min_length=1)
	inputs: tuple[str, ...] = ()
	steps: tuple[RecipeStep, ...] = Field(min_length=1)

	@model_validator(mode="after")
	def graph(self):
		identities = {step.id for step in self.steps}
		if len(identities) != len(self.steps) or len(set(self.inputs)) != len(self.inputs):
			raise ValueError("Duplicate recipe step or input")
		for step in self.steps:
			for ref in references(step.arguments):
				if "$input" in ref and (set(ref) != {"$input"} or ref["$input"] not in self.inputs):
					raise ValueError("Unknown recipe input reference")
				if "$step" in ref and (
					set(ref) != {"$step", "output"}
					or ref["$step"] not in identities
					or type(ref["output"]) is not int
					or ref["output"] < 0
				):
					raise ValueError("Invalid recipe step output reference")
			if not set(step.depends_on) <= identities:
				raise ValueError("Unknown recipe dependency")
		self.ordered_steps()
		return self

	def ordered_steps(self):
		remaining, ordered = list(self.steps), []
		completed: set[str] = set()
		while remaining:
			ready = [step for step in remaining if self.dependencies(step) <= completed]
			if not ready:
				raise ValueError("Recipe graph contains a cycle")
			for step in ready:
				remaining.remove(step)
				completed.add(step.id)
				ordered.append(step)
		return tuple(ordered)

	def dependencies(self, step):
		return set(step.depends_on) | {ref["$step"] for ref in references(step.arguments) if "$step" in ref}


class RecipeRevision(RecipeModel):
	number: int = Field(ge=1)
	recipe: MediaRecipe


class StepReceipt(RecipeModel):
	outputs: tuple[str, ...]
	hashes: dict[str, str]


class RecipeRun(RecipeModel):
	id: str
	revision: int = Field(ge=1)
	recipe: RecipeRevision
	inputs: dict[str, JsonValue]
	jobs: dict[str, str] = Field(default_factory=dict)
	completed: dict[str, StepReceipt] = Field(default_factory=dict)
	current_step: str | None = None
	input_hashes: dict[str, str] = Field(default_factory=dict)
	status: Literal["ready", "running", "awaiting_authorization", "succeeded", "failed", "cancelling", "cancelled"]
	error: str = ""


@runtime_checkable
class MediaWorkflowPort(Protocol):
	def save_recipe(self, recipe: MediaRecipe, expected_revision: int) -> RecipeRevision: ...
	def read_recipe(self, recipe_id: str, revision: int | None = None) -> RecipeRevision: ...
	def start(self, recipe: RecipeRevision, inputs: dict[str, JsonValue]) -> RecipeRun: ...
	def read(self, run_id: str) -> RecipeRun: ...
	def pending_request(self, run_id: str) -> dict[str, JsonValue]: ...
	def bind_job(self, run_id: str, job_id: str) -> RecipeRun: ...
	async def advance(self, run_id: str) -> RecipeRun: ...
	async def cancel(self, run_id: str) -> RecipeRun: ...
	async def reconcile(self, run_id: str, outputs: tuple[str, ...]) -> RecipeRun: ...
	async def retry(self, run_id: str) -> RecipeRun: ...


WORKFLOWS = ServiceKey[MediaWorkflowPort]("media.workflows.v1", MediaWorkflowPort)
