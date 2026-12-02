"""Godot project, export and native playtest contracts. Godot 工程、导出与原生试玩契约。"""

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.general.development.app_runtime.contracts import ProcessRecord


class GodotRun(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	directory: str
	scene: str = ""
	headless: bool = True
	lifetime: float = Field(default=60, gt=0, le=3600)


class GodotExport(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	directory: str
	preset: str = Field(min_length=1)
	output: str
	mode: Literal["debug", "release", "pack"] = "debug"
	timeout: float = Field(default=120, gt=0, le=600)


class GodotStep(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	kind: Literal["wait", "action", "click", "key", "assert", "snapshot", "seed", "call"]
	frames: int = Field(default=1, ge=1, le=300)
	target: str = "."
	property: str = ""
	value: JsonValue = None
	name: str = ""
	x: float = 0
	y: float = 0

	@model_validator(mode="after")
	def validate_operation(self):
		if self.kind in {"action", "key", "call"} and not self.name:
			raise ValueError("Input actions, keys and hooks require a name")
		if self.kind == "assert" and not self.property:
			raise ValueError("Assertions require a property")
		if self.kind == "seed" and type(self.value) is not int:
			raise ValueError("Seed must be an integer")
		if self.kind == "call" and self.value is not None and not isinstance(self.value, list):
			raise ValueError("Hook arguments must be an array")
		return self


class GodotTest(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	directory: str
	scene: str = ""
	steps: tuple[GodotStep, ...] = Field(min_length=1, max_length=100)
	headless: bool = True
	timeout: float = Field(default=30, gt=0, le=120)
	label: str = "playtest"


class GodotEvidence(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str
	engine_version: str
	request: GodotTest
	passed: bool
	checks: tuple[dict[str, JsonValue], ...]
	snapshots: tuple[str, ...]
	snapshot_hashes: dict[str, str]
	file_hashes: dict[str, str]
	report_path: str
	stdout: str
	stderr: str
	stdout_path: str | None = None
	stderr_path: str | None = None


@runtime_checkable
class GodotPort(Protocol):
	async def inspect(self, directory: str) -> dict: ...
	async def import_project(self, directory: str) -> dict: ...
	async def run(self, request: GodotRun) -> ProcessRecord: ...
	async def export(self, request: GodotExport) -> dict: ...
	async def test(self, request: GodotTest) -> GodotEvidence: ...
	def evidence(self, test_id: str) -> GodotEvidence: ...


GODOT = ServiceKey[GodotPort]("game.godot.v1", GodotPort)
