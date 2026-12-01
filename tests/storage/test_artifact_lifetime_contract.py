"""All artifact representations share one explicit lifetime contract. 所有制品表示共用显式生命周期契约。"""

import time

import pytest

from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.extensions.artifacts import ArtifactLifetime


@pytest.mark.parametrize("kind", ["text", "bytes", "file_ref"])
async def test_lifetime_separates_run_cleanup_durability_and_expiry(kind, tmp_path):
	store = InMemoryArtifactStore(default_ttl=0)
	path = tmp_path / "payload.txt"
	path.write_text("payload")
	value = {"text": "payload", "bytes": b"payload", "file_ref": str(path)}[kind]
	put = getattr(store, f"put_{kind}")
	metadata = {"label": "original"}
	temporary = await put(value, metadata, lifetime=ArtifactLifetime(run_id="first"))
	retained = await put(value, lifetime=ArtifactLifetime(run_id="first", durable=True, expires_at=1))
	other = await put(value, lifetime=ArtifactLifetime(run_id="second"))
	await store.delete_run("first")
	assert await store.stat(temporary.id) is None
	assert (await store.read(retained.id)).content == "payload"
	assert (await store.read(other.id)).content == "payload"
	assert metadata == {"label": "original"}
	assert retained.metadata["durable"] is True and "expires_at" not in retained.metadata
	deadline = time.time() + 60
	expiring = await put(value, lifetime=ArtifactLifetime(expires_at=deadline))
	await store.gc(now=deadline + 1)
	assert await store.stat(expiring.id) is None
	assert await store.stat(retained.id) is not None
