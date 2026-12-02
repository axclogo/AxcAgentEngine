"""Versioned application sources and delivery contracts. 应用源码版本与交付契约。"""

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from axc_agent_engine.kernel import ServiceKey


class SourceFile(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	path: str = Field(min_length=1)
	sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
	size: int = Field(ge=0)
	executable: bool = False


class CommitRequest(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	project_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
	directory: str
	files: tuple[str, ...] = Field(min_length=1)
	expected_revision: int = Field(ge=0)
	design: str = ""
	asset_ids: tuple[str, ...] = ()
	engine: str = Field(min_length=1)


class SourceRevision(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	project_id: str
	number: int
	engine: str
	design: str
	asset_ids: tuple[str, ...]
	files: tuple[SourceFile, ...]
	digest: str


class SourceArchive(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	path: str
	sha256: str
	revision: SourceRevision


@runtime_checkable
class ProjectPort(Protocol):
	def list_projects(self, after: str = "", limit: int = 100) -> tuple[SourceRevision, ...]: ...
	def commit(self, request: CommitRequest) -> SourceRevision: ...
	def read(self, project_id: str, revision: int | None = None) -> SourceRevision: ...
	def history(self, project_id: str) -> tuple[int, ...]: ...
	def checkout(self, project_id: str, revision: int, directory: str) -> SourceRevision: ...
	def diff(self, project_id: str, before: int, after: int) -> dict[str, tuple[str, ...]]: ...
	def archive(self, project_id: str, revision: int, output: str) -> SourceArchive: ...
	def unpack(self, archive: str, directory: str) -> SourceRevision: ...


PROJECTS = ServiceKey[ProjectPort]("app.projects.v1", ProjectPort)
