"""Reusable interaction sessions and independent checks. 可复用交互会话与独立检查契约。"""

import asyncio
from pathlib import Path
from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from axc_agent_engine.kernel import ServiceKey


class SessionSpec(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	url: str
	width: int = Field(default=640, ge=128, le=1920)
	height: int = Field(default=360, ge=128, le=1080)
	record_video: bool = False
	lifetime: float = Field(default=60, gt=0, le=300)


class Interaction(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	kind: Literal["click", "tap", "fill", "key", "wait", "resize", "bridge", "move", "scroll"]
	selector: str = ""
	text: str = ""
	role: str = ""
	name: str = ""
	test_id: str = ""
	x: float = 0
	y: float = 0
	duration_ms: int = Field(default=0, ge=0, le=5000)
	width: int = Field(default=640, ge=128, le=1920)
	height: int = Field(default=360, ge=128, le=1080)
	method: Literal["snapshot", "reset", "step", "setSeed"] = "snapshot"
	value: JsonValue = None


class Observation(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	session_id: str
	url: str
	title: str
	text: str
	state: JsonValue = None
	errors: tuple[str, ...] = ()
	console: tuple[str, ...] = ()


class Capture(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	path: str
	sha256: str
	session_id: str


class Assertion(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	kind: Literal["text_contains", "title_equals", "state_equals", "no_errors"]
	path: tuple[str, ...] = ()
	expected: JsonValue = None


class TestStep(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	action: Interaction | None = None
	checks: tuple[Assertion, ...] = ()
	capture: bool = True


class TestPlan(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	session: SessionSpec
	source_digest: str = Field(min_length=1)
	steps: tuple[TestStep, ...] = Field(min_length=1, max_length=100)
	label: str = "interaction-test"


class TestEvidence(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str
	plan: TestPlan
	passed: bool
	checks: tuple[dict[str, JsonValue], ...]
	observations: tuple[Observation, ...]
	captures: tuple[Capture, ...]
	video: str | None = None


@runtime_checkable
class InteractionSession(Protocol):
	lock: asyncio.Lock

	async def inspect(self, state: bool = False) -> Observation: ...
	async def act(self, action: Interaction) -> Observation: ...
	async def capture(self) -> Capture: ...
	async def close(self) -> dict: ...


@runtime_checkable
class InteractionDriver(Protocol):
	async def open(self, spec: SessionSpec, folder: Path) -> InteractionSession: ...


@runtime_checkable
class InteractionPort(Protocol):
	def active(self) -> tuple[str, ...]: ...
	async def open(self, spec: SessionSpec) -> str: ...
	async def inspect(self, session_id: str, *, state: bool = False) -> Observation: ...
	async def act(self, session_id: str, action: Interaction) -> Observation: ...
	async def act_together(self, actions: dict[str, Interaction]) -> dict[str, Observation]: ...
	async def capture(self, session_id: str) -> Capture: ...
	async def end(self, session_id: str) -> dict: ...
	async def test(self, plan: TestPlan) -> TestEvidence: ...
	def evidence(self, test_id: str) -> TestEvidence: ...


INTERACTION = ServiceKey[InteractionPort]("testing.interaction.v1", InteractionPort)
