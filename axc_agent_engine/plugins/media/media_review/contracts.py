"""Evidence-bound media review; never task acceptance. 绑定媒体证据的审查，不代替任务验收。"""

from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, computed_field, model_validator

from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.media.media_processing.contracts import CropRegion, MediaInfo


class ReviewRules(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
	duration: float | None = Field(default=None, gt=0)
	tolerance: float = Field(default=0.15, ge=0)
	width: int | None = Field(default=None, gt=0)
	height: int | None = Field(default=None, gt=0)
	require_video: bool = True
	require_audio: bool = True
	semantic: bool = False

	@model_validator(mode="after")
	def validate_checks(self) -> Self:
		if (self.width is None) != (self.height is None):
			raise ValueError("Review dimensions require both width and height")
		if not any((self.require_video, self.require_audio, self.duration, self.width, self.semantic)):
			raise ValueError("Review requires at least one explicit check")
		return self


class FindingLocation(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
	asset_id: str | None = Field(default=None, min_length=1)
	component: Literal["media", "video", "audio", "subtitle", "frame"] = "media"
	start: float | None = Field(default=None, ge=0)
	end: float | None = Field(default=None, ge=0)
	track_index: int | None = Field(default=None, ge=0, strict=True)
	frame_index: int | None = Field(default=None, ge=0, strict=True)
	region: CropRegion | None = None

	@model_validator(mode="after")
	def validate_interval(self) -> Self:
		if self.end is not None and (self.start is None or self.end < self.start):
			raise ValueError("Finding end requires a start and cannot precede it")
		return self


class Finding(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	code: str = Field(min_length=1)
	message: str = Field(min_length=1)
	severity: Literal["error", "warning"] = "error"
	location: FindingLocation | None = None
	expected: JsonValue = None
	actual: JsonValue = None
	evidence: tuple[Annotated[str, Field(min_length=1)], ...] = ()


class ReviewReport(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	media: MediaInfo
	rules: ReviewRules
	brief: str
	checks: tuple[str, ...]
	findings: tuple[Finding, ...]

	def _passed(self) -> bool:
		return not any(item.severity == "error" for item in self.findings)

	passed = computed_field(property(_passed))


@runtime_checkable
class SemanticReviewer(Protocol):
	async def review(self, media: MediaInfo, brief: str) -> tuple[Finding, ...]: ...


@runtime_checkable
class ReviewPort(Protocol):
	def validate(self, rules: ReviewRules, brief: str = "") -> None: ...
	async def review(self, path: str, rules: ReviewRules, brief: str = "") -> ReviewReport: ...


REVIEW = ServiceKey[ReviewPort]("media.review.v1", ReviewPort)
