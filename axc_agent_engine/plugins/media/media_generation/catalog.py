"""Explicit model capabilities validated before quoting or submitting. 报价与提交前校验显式模型能力。"""

from jsonschema import Draft202012Validator
from pydantic import BaseModel, ConfigDict, Field, JsonValue


class ModelCapability(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str = Field(min_length=1)
	kinds: tuple[str, ...] = Field(min_length=1)
	operations: tuple[str, ...] = ("generate",)
	parameter_schema: dict[str, JsonValue] = Field(default_factory=lambda: {"type": "object"})
	required_roles: tuple[str, ...] = ()
	maximum_references: int = Field(default=16, ge=0)


class CatalogProvider:
	def __init__(self, provider, models: tuple[ModelCapability, ...]):
		self._provider = provider
		self._models = {model.id: model for model in models}
		if not models or len(self._models) != len(models):
			raise ValueError("Model catalog must contain distinct models")
		for model in models:
			Draft202012Validator.check_schema(model.parameter_schema)

	def catalog(self):
		return tuple(self._models.values())

	def validate(self, request):
		if request.model not in self._models:
			raise ValueError("Generation model is not in the host-selected catalog")
		model = self._models[request.model]
		if request.kind not in model.kinds or request.operation not in model.operations:
			raise ValueError("Model does not support this media kind or operation")
		if len(request.references) > model.maximum_references:
			raise ValueError("Too many generation references")
		if any(not request.reference_roles.get(role) for role in model.required_roles):
			raise ValueError("Required generation reference role is missing")
		Draft202012Validator(model.parameter_schema).validate(request.parameters)

	async def quote(self, request):
		self.validate(request)
		return await self._provider.quote(request)

	async def submit(self, request, idempotency_key, quote):
		self.validate(request)
		return await self._provider.submit(request, idempotency_key, quote)

	async def lookup(self, idempotency_key):
		return await self._provider.lookup(idempotency_key)

	async def cancel(self, idempotency_key):
		return await self._provider.cancel(idempotency_key)
