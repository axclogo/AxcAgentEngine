"""Content and provenance identities for immutable task artifacts. 不可变任务产物的内容与来源身份。"""

import hashlib

from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskErrorCode
from axc_agent_engine.plugins.runtime.task_runtime.models import ArtifactRef, TaskLease
from axc_agent_engine.plugins.runtime.task_runtime.schema import content_hash


def artifact_reference(lease: TaskLease, content: bytes, media_type: str) -> ArtifactRef:
	digest = hashlib.sha256(content).hexdigest()
	identity = [lease.scope_id, lease.task_id, lease.attempt_id, digest, media_type, len(content)]
	return ArtifactRef(
		protocol_version=1,
		scope_id=lease.scope_id,
		artifact_id=content_hash(identity),
		content_hash=digest,
		size=len(content),
		media_type=media_type,
		producer_task_id=lease.task_id,
		producer_attempt_id=lease.attempt_id,
	)


def validate_artifact(ref: ArtifactRef, content: bytes) -> None:
	identity = [ref.scope_id, ref.producer_task_id, ref.producer_attempt_id, ref.content_hash, ref.media_type, ref.size]
	if ref.artifact_id != content_hash(identity) or ref.content_hash != hashlib.sha256(content).hexdigest():
		raise InvalidTaskError(TaskErrorCode.ARTIFACT_MISMATCH, "Artifact content or provenance was modified")
	if ref.size != len(content):
		raise InvalidTaskError(TaskErrorCode.ARTIFACT_MISMATCH, "Artifact size does not match the stored content")
