"""Workspace asset records and explicit retention. 工作区素材记录与显式保留契约。"""

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.media.media_processing.contracts import MediaInfo


class AssetImport(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	path: str
	name: str = Field(min_length=1)
	kind: Literal["image", "video", "audio", "subtitle", "text", "font", "depth", "mesh"]
	tags: tuple[str, ...] = ()
	provenance: str = Field(min_length=1)
	license: str = ""


class AssetRecord(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str
	revision: int = Field(ge=1)
	name: str
	kind: str
	path: str
	sha256: str
	size: int = Field(ge=0)
	tags: tuple[str, ...] = ()
	provenance: str
	license: str = ""
	archived: bool = False
	media: MediaInfo | None = None


@runtime_checkable
class AssetLibraryPort(Protocol):
	async def import_file(self, request: AssetImport) -> AssetRecord: ...
	def read(self, asset_id: str) -> AssetRecord: ...
	def search(
		self, query: str = "", *, kind: str | None = None, tag: str | None = None
	) -> tuple[AssetRecord, ...]: ...
	def update(self, asset_id: str, expected_revision: int, changes: dict) -> AssetRecord: ...
	def pin(self, owner: str, asset_ids: tuple[str, ...]) -> None: ...
	def usage(self) -> dict[str, int]: ...


ASSETS = ServiceKey[AssetLibraryPort]("media.assets.v1", AssetLibraryPort)
