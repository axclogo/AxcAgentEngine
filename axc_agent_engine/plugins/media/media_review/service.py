"""Technical checks and explicitly selected semantic review. 技术检查与显式选择的语义审查。"""

from typing import Literal

from pydantic import JsonValue

from axc_agent_engine.plugins.media.media_processing.contracts import ProcessingPort

from .contracts import Finding, FindingLocation, ReviewReport, ReviewRules, SemanticReviewer


class ReviewService:
	def __init__(self, processing: ProcessingPort, reviewer: SemanticReviewer | None = None):
		self._processing, self._reviewer = processing, reviewer

	def validate(self, rules: ReviewRules, brief: str = "") -> None:
		if rules.semantic and (self._reviewer is None or not brief.strip()):
			raise ValueError("Semantic review requires a host reviewer and a nonempty brief")

	async def review(self, path: str, rules: ReviewRules, brief: str = "") -> ReviewReport:
		self.validate(rules, brief)
		info = await self._processing.probe(path)
		findings = []
		checks: dict[str, tuple[bool, JsonValue, JsonValue, Literal["media", "video", "audio"]]] = {}
		if rules.require_video:
			checks["video_stream"] = (info.has_video, True, info.has_video, "video")
		if rules.require_audio:
			checks["audio_stream"] = (info.has_audio, True, info.has_audio, "audio")
		if rules.width is not None:
			expected_size: JsonValue = [rules.width, rules.height]
			actual_size: JsonValue = [info.width, info.height]
			checks["dimensions"] = (actual_size == expected_size, expected_size, actual_size, "video")
		if rules.duration is not None:
			checks["duration"] = (
				abs(info.duration - rules.duration) <= rules.tolerance,
				rules.duration,
				info.duration,
				"media",
			)
		for code, (passed, expected, actual, component) in checks.items():
			if not passed:
				findings.append(
					Finding(
						code=code,
						message=f"Media does not satisfy {code}",
						location=FindingLocation(component=component),
						expected=expected,
						actual=actual,
					)
				)
		if rules.semantic:
			assert self._reviewer is not None
			findings.extend(await self._reviewer.review(info, brief))
		return ReviewReport(
			media=info,
			rules=rules,
			brief=brief,
			checks=tuple(checks) + (("semantic",) if rules.semantic else ()),
			findings=tuple(findings),
		)
