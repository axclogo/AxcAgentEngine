"""Host artifact operations and capacity failures. 宿主制品操作与容量失败。"""

import asyncio

import pytest

from axc_agent_engine.host import (
	ArtifactCollectionResult,
	ArtifactLifetime,
	ArtifactRead,
	ArtifactSearchMatch,
	ArtifactStats,
	InMemoryArtifactStore,
	InvalidArgumentError,
	NotFoundError,
	StateConflictError,
)


@pytest.mark.parametrize("durable", [False, True])
async def test_full_retained_capacity_fails_without_eviction_or_hang(durable):
	store = InMemoryArtifactStore(max_entries=1, default_ttl_seconds=None)
	retained = await store.write_text("retained", lifetime=ArtifactLifetime(durable=True))
	with pytest.raises(StateConflictError, match="capacity"):
		await asyncio.wait_for(store.write_text("new", lifetime=ArtifactLifetime(durable=durable)), timeout=1)
	assert (await store.get_artifact(retained.id)).id == retained.id
	assert (await store.read_artifact(retained.id)).content == "retained"
	assert store.get_stats().entries == 1


async def test_oversized_incoming_does_not_discard_existing_artifacts():
	store = InMemoryArtifactStore(max_bytes=4, default_ttl_seconds=None)
	first = await store.write_text("old")
	with pytest.raises(StateConflictError):
		await store.write_bytes(b"oversized")
	assert (await store.read_artifact(first.id)).content == "old"
	second = await store.write_bytes(b"new!")
	assert await store.find_artifact(first.id) is None
	assert (await store.get_artifact(second.id)).size == 4


async def test_real_file_search_empty_content_and_release(tmp_path):
	path = tmp_path / "tool-output.txt"
	path.write_text("alpha\nneedle\n", encoding="utf-8")
	store = InMemoryArtifactStore(default_ttl_seconds=None)
	ref = await store.register_file(str(path), lifetime=ArtifactLifetime(run_id="run"))
	matches = await store.search_artifact(ref.id, "needle")
	assert matches == [ArtifactSearchMatch(line=2, text="needle", offset=6)]
	empty = await store.write_text("")
	assert (await store.read_artifact(empty.id)).eof
	assert await store.search_artifact(empty.id, "anything") == []
	await store.delete_run_artifacts("run")
	assert path.read_text() == "alpha\nneedle\n"
	with pytest.raises(NotFoundError):
		await store.get_artifact(ref.id)
	with pytest.raises(NotFoundError):
		await store.read_artifact(ref.id)
	with pytest.raises(NotFoundError):
		await store.search_artifact(ref.id, "needle")
	with pytest.raises(NotFoundError):
		await store.delete_artifact(ref.id)
	assert await store.find_artifact(ref.id) is None
	assert isinstance(store.get_stats(), ArtifactStats)
	assert isinstance(await store.collect_garbage(now=0), ArtifactCollectionResult)


async def test_byte_offsets_are_consistent_across_text_and_bytes():
	store = InMemoryArtifactStore()
	for write, content in ((store.write_text, "中文hello"), (store.write_bytes, "中文hello".encode())):
		ref = await write(content)
		first = await store.read_artifact(ref.id, limit=6)
		assert isinstance(first, ArtifactRead)
		assert first.content == "中文"
		assert first.next_offset == 6
		last = await store.read_artifact(ref.id, offset=first.next_offset, limit=5)
		assert last.content == "hello" and last.eof


@pytest.mark.parametrize(
	"field,value",
	[
		("max_entries", 0),
		("max_bytes", -1),
		("max_entries", True),
		("default_ttl_seconds", 0),
		("default_ttl_seconds", float("nan")),
		("default_ttl_seconds", float("inf")),
		("default_ttl_seconds", True),
	],
)
def test_invalid_capacity_or_expiry_fails(field, value):
	with pytest.raises(InvalidArgumentError):
		InMemoryArtifactStore(**{field: value})


@pytest.mark.parametrize(
	"operation,options",
	[
		("read_artifact", {"offset": -1}),
		("read_artifact", {"limit": 0}),
		("read_artifact", {"offset": True}),
		("read_artifact", {"limit": "3"}),
		("read_artifact_page", {"page": 0}),
		("read_artifact_page", {"page_size": -1}),
		("search_artifact", {"query": ""}),
		("search_artifact", {"query": "x", "max_results": 0}),
	],
)
async def test_invalid_read_arguments_are_not_coerced(operation, options):
	store = InMemoryArtifactStore()
	ref = await store.write_text("value")
	with pytest.raises(InvalidArgumentError):
		await getattr(store, operation)(ref.id, **options)


async def test_registered_file_removed_by_owner_is_missing(tmp_path):
	path = tmp_path / "output.txt"
	path.write_text("original")
	store = InMemoryArtifactStore()
	ref = await store.register_file(str(path))
	path.unlink()
	with pytest.raises(NotFoundError, match="source file"):
		await store.read_artifact(ref.id)
	with pytest.raises(NotFoundError, match="source file"):
		await store.search_artifact(ref.id, "original")
