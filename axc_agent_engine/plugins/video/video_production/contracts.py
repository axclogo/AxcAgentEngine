"""Pinned production specifications and durable progress. 固定版本的制作规格与持久进度。"""

from typing import Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.media.media_processing.contracts import CaptionStyle, MediaInfo, RenderSpec
from axc_agent_engine.plugins.media.media_review.contracts import ReviewReport, ReviewRules
from axc_agent_engine.plugins.video.video_project.contracts import Revision


class ProductionSpec(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
	project_id: str = Field(min_length=1)
	project_revision: int = Field(ge=1)
	jobs: dict[str, str] = Field(default_factory=dict)
	output: str = Field(min_length=1)
	width: int = Field(default=1280, ge=16, le=4096, multiple_of=2)
	height: int = Field(default=720, ge=16, le=4096, multiple_of=2)
	fps: int = Field(default=24, ge=1, le=60)
	music_asset: str | None = None
	music_volume: float = Field(default=0.2, ge=0, le=2)
	subtitle_asset: str | None = None
	subtitle_mode: Literal["soft", "burn"] = "soft"
	caption_style: CaptionStyle = Field(default_factory=CaptionStyle)
	semantic_review: bool = False


class ProductionRecord(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str
	revision: int = Field(ge=1)
	spec: ProductionSpec
	project: Revision
	status: Literal[
		"prepared", "generating", "rendering", "reviewing", "ready", "rejected", "failed", "cancelling", "cancelled"
	]
	error: str = ""
	render: RenderSpec | None = None
	input_hashes: dict[str, str] = Field(default_factory=dict)
	rules: ReviewRules | None = None
	media: MediaInfo | None = None
	review: ReviewReport | None = None


@runtime_checkable
class ProductionPort(Protocol):
	def prepare(self, spec: ProductionSpec) -> ProductionRecord: ...
	def read(self, production_id: str) -> ProductionRecord: ...
	async def advance(self, production_id: str) -> ProductionRecord: ...
	async def cancel(self, production_id: str) -> ProductionRecord: ...
	async def reconcile_render(self, production_id: str, receipt: MediaInfo) -> ProductionRecord: ...
	async def retry_render(self, production_id: str) -> ProductionRecord: ...


PRODUCTION = ServiceKey[ProductionPort]("video.production.v1", ProductionPort)
