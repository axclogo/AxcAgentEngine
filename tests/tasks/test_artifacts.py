"""Immutable bytes and provenance checks. 不可变字节内容与来源检查。"""

import pytest

from axc_agent_engine.adapters.storage.task_artifacts import FileTaskArtifactStore, InMemoryTaskArtifactStore
from axc_agent_engine.extensions.errors import HostActionRequiredError
from axc_agent_engine.plugins.runtime.task_runtime.domain.artifacts import artifact_reference
from axc_agent_engine.plugins.runtime.task_runtime.errors import TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import TaskLease


@pytest.fixture(params=["memory", "file"])
def artifacts(request, tmp_path):
	return InMemoryTaskArtifactStore() if request.param == "memory" else FileTaskArtifactStore(tmp_path)


async def test_artifact_content_and_provenance_are_checked(artifacts):
	lease = TaskLease(scope_id="scope", task_id="task", attempt_id="attempt", worker_id="worker", fence=1)
	data = "中文产物\x00".encode()
	ref = artifact_reference(lease, data, "application/octet-stream")
	await artifacts.put(ref, data)
	await artifacts.put(ref, data)
	assert await artifacts.read(ref) == data
	with pytest.raises(TaskError):
		await artifacts.put(ref, b"changed")
	with pytest.raises((TaskError, FileNotFoundError)):
		await artifacts.read(ref.model_copy(update={"scope_id": "other"}))
	with pytest.raises(TaskError):
		await artifacts.read(ref.model_copy(update={"producer_task_id": "forged"}))


async def test_memory_capacity_does_not_evict_live_artifacts():
	store = InMemoryTaskArtifactStore(max_bytes=4)
	lease = TaskLease(scope_id="scope", task_id="task", attempt_id="attempt", worker_id="worker", fence=1)
	first = artifact_reference(lease, b"1234", "text/plain")
	await store.put(first, b"1234")
	with pytest.raises(HostActionRequiredError, match="capacity"):
		await store.put(artifact_reference(lease, b"5", "text/plain"), b"5")
	assert await store.read(first) == b"1234"


async def test_host_paths_capacity_and_declared_sizes_are_validated(tmp_path):
	import hashlib

	from axc_agent_engine.plugins.runtime.task_runtime.schema import content_hash

	with pytest.raises(ValueError):
		InMemoryTaskArtifactStore(max_bytes=0)
	file = tmp_path / "file"
	file.write_text("not a directory")
	with pytest.raises(ValueError):
		FileTaskArtifactStore(file)
	root = tmp_path / "artifacts"
	root.mkdir()
	store = FileTaskArtifactStore(root)
	lease = TaskLease(scope_id="scope", task_id="task", attempt_id="attempt", worker_id="worker", fence=1)
	ref = artifact_reference(lease, b"abc", "text/plain")
	identity = [ref.scope_id, ref.producer_task_id, ref.producer_attempt_id, ref.content_hash, ref.media_type, 100]
	with pytest.raises(TaskError, match="size"):
		await store.put(ref.model_copy(update={"size": 100, "artifact_id": content_hash(identity)}), b"abc")
	(root / hashlib.sha256(b"scope").hexdigest()).symlink_to(tmp_path, target_is_directory=True)
	with pytest.raises(TaskError, match="escaped"):
		await store.put(ref, b"abc")
