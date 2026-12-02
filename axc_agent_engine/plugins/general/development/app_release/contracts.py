"""Immutable build delivery and queryable publication. 不可变构建交付与可查询发布契约。"""

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from axc_agent_engine.kernel import ServiceKey


class ReleaseRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	directory: str
	files: tuple[str, ...] = Field(min_length=1)
	source_digest: str = Field(min_length=1)
	entrypoint: str


class Publication(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	job_id: str = Field(min_length=1)
	status: Literal["pending", "ready", "failed", "cancelled"]
	location: str = ""
	detail: str = ""


class Release(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str
	request: ReleaseRequest
	files: dict[str, str]
	directory: str
	status: Literal["prepared", "submitting", "unknown", "pending", "ready", "failed", "cancelled"]
	publication: Publication | None = None


@runtime_checkable
class Publisher(Protocol):
	async def submit(self, request_id: str, release: Release) -> Publication: ...
	async def query(self, request_id: str) -> Publication: ...
	async def cancel(self, request_id: str) -> Publication: ...


@runtime_checkable
class ReleasePort(Protocol):
	def list_releases(self, after: str = "", limit: int = 100) -> tuple[Release, ...]: ...
	def prepare(self, request: ReleaseRequest) -> Release: ...
	def read(self, release_id: str) -> Release: ...
	async def publish(self, release_id: str) -> Release: ...
	async def reconcile(self, release_id: str) -> Release: ...
	async def cancel(self, release_id: str) -> Release: ...


RELEASES = ServiceKey[ReleasePort]("app.releases.v1", ReleasePort)
