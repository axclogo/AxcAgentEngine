"""Independent task verification over pinned production and current files. 按固定制作记录与实际文件独立验收任务。"""

import json

from axc_agent_engine.plugins.media.media_processing.contracts import ProcessingPort
from axc_agent_engine.plugins.runtime.task_runtime.models import VerificationRecord
from axc_agent_engine.plugins.runtime.task_runtime.verification import VerificationInput, Verifier, result_hash

from .contracts import ProductionPort

PRODUCTION_RULE_SCHEMA = {
	"type": "object",
	"properties": {"production_id": {"type": "string", "minLength": 1}, "require_semantic": {"type": "boolean"}},
	"required": ["production_id", "require_semantic"],
	"additionalProperties": False,
}


def _timeline(record):
	project = record.project.project
	if record.render is not None and record.render.timeline is not None:
		return _edit_timeline(record)
	position, entries = 0.0, []
	durations = record.render.frame_durations if record.render is not None else ()
	for index, clip in enumerate(record.render.clips if record.render is not None else ()):
		entry = {
			"index": index,
			"start": position,
			"end": position + durations[index],
			"source": clip.model_dump(mode="json"),
		}
		if project.timeline:
			entry["asset_id"] = project.timeline[index].asset_id
		else:
			shot = project.shots[index]
			entry.update(shot_id=shot.id, scene_id=shot.scene_id, asset_id=shot.asset_id)
		entries.append(entry)
		position += durations[index]
	return entries


def _edit_timeline(record):
	render = record.render
	assets = {clip.id: clip.source for clip in record.project.project.edit_timeline.clips}
	return [
		{
			"index": index,
			"clip_id": clip.id,
			"track_id": clip.track_id,
			"asset_id": assets[clip.id],
			"start": render.frame_at(clip.start) / render.fps,
			"end": render.frame_at(clip.start + clip.duration) / render.fps,
			"source": clip.model_dump(mode="json"),
		}
		for index, clip in enumerate(render.timeline.visible_clips)
	]


def _evidence(record):
	return {
		"production_id": record.id,
		"production_revision": record.revision,
		"status": record.status,
		"project_id": record.project.project.id,
		"project_revision": record.project.number,
		"generation_jobs": dict(record.spec.jobs),
		"input_hashes": dict(record.input_hashes),
		"error": record.error,
		"timeline": _timeline(record),
		"review": record.review.model_dump(mode="json") if record.review is not None else None,
	}


def production_verifier(production: ProductionPort, processing: ProcessingPort) -> Verifier:
	"""Host binds services from its retained child scope. 宿主从自己持有的子作用域绑定服务。"""

	async def verify(request: VerificationInput) -> VerificationRecord:
		result = request.record.attempts[-1].result
		assert result is not None
		identifier = request.check.rule["production_id"]
		if not isinstance(identifier, str):
			raise TypeError("production_id must be a string")
		record = production.read(identifier)
		evidence = _evidence(record)
		checks = {
			"production_ready": record.status == "ready",
			"review_passed": record.review is not None and record.review.passed,
		}
		if record.review is not None and record.media is not None:
			actual = await processing.probe(record.media.path)
			evidence["actual"] = actual.model_dump(mode="json")
			checks["file_hash"] = actual.sha256 == record.media.sha256 == record.review.media.sha256
			checks["candidate"] = result.output == {"production_id": record.id, "sha256": actual.sha256}
		if request.check.rule["require_semantic"]:
			checks["semantic_review"] = record.review is not None and "semantic" in record.review.checks
		evidence["checks"] = checks
		evidence["failed_checks"] = [name for name, passed in checks.items() if not passed]
		return VerificationRecord(
			check_id=request.check.check_id,
			verifier_id=request.check.verifier_id,
			contract_hash=request.record.contract.digest,
			result_hash=result_hash(result),
			passed=all(checks.values()),
			detail=json.dumps(evidence, ensure_ascii=False, allow_nan=False),
		)

	return verify
