"""All artifact representations share one explicit lifetime contract. 所有制品表示共用显式生命周期契约。"""

import time

import pytest

from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.extensions.artifacts import ArtifactLifetime


@pytest.mark.parametrize("kind", ["text", "bytes", "file_ref"])
async def test_lifetime_separates_run_cleanup_durability_and_expiry(kind, tmp_path):
	store = InMemoryArtifactStore(default_ttl_seconds=None)
	path = tmp_path / "payload.txt"
	path.write_text("payload")
	value = {"text": "payload", "bytes": b"payload", "file_ref": str(path)}[kind]
	put = {"text": store.write_text, "bytes": store.write_bytes, "file_ref": store.register_file}[kind]
	metadata = {"label": "original"}
	temporary = await put(value, metadata, lifetime=ArtifactLifetime(run_id="first"))
	retained = await put(value, lifetime=ArtifactLifetime(run_id="first", durable=True, expires_at=1))
	other = await put(value, lifetime=ArtifactLifetime(run_id="second"))
	await store.delete_run_artifacts("first")
	assert await store.find_artifact(temporary.id) is None
	assert (await store.read_artifact(retained.id)).content == "payload"
	assert (await store.read_artifact(other.id)).content == "payload"
	assert metadata == {"label": "original"}
	assert retained.metadata["durable"] is True and "expires_at" not in retained.metadata
	deadline = time.time() + 60
	expiring = await put(value, lifetime=ArtifactLifetime(expires_at=deadline))
	await store.collect_garbage(now=deadline + 1)
	assert await store.find_artifact(expiring.id) is None
	assert await store.find_artifact(retained.id) is not None
