import os
import time

import pytest

from axc_agent_engine.adapters.storage.artifact_store import InMemoryArtifactStore
from axc_agent_engine.host import ArtifactLifetime, ArtifactStore, NotFoundError


class TestInMemoryArtifactStore:
	@pytest.mark.asyncio
	async def test_put_text_read_page_search_and_stat(self):
		store = InMemoryArtifactStore(default_ttl_seconds=None)
		ref = await store.write_text(
			content="alpha\nbeta\nalphabet", metadata={"source": "test"}, lifetime=ArtifactLifetime(run_id="run-1")
		)

		assert isinstance(store, ArtifactStore)
		assert ref.kind == "text"
		assert ref.metadata["run_id"] == "run-1"
		assert (await store.read_artifact(ref.id, offset=0, limit=5)).content == "alpha"
		assert (await store.read_artifact_page(ref.id, page=2, page_size=5)).content == "\nbeta"
		matches = await store.search_artifact(ref.id, "alpha")
		assert [match.to_dict()["line"] for match in matches] == [1, 3]
		assert (await store.find_artifact(ref.id)).metadata["source"] == "test"

	@pytest.mark.asyncio
	async def test_search_reports_byte_offset_for_crlf_lines(self):
		store = InMemoryArtifactStore(default_ttl_seconds=None)
		ref = await store.write_text("a\r\nb")
		matches = await store.search_artifact(ref.id, "b")
		assert [(match.line, match.offset) for match in matches] == [(2, 3)]

	@pytest.mark.asyncio
	async def test_put_bytes_reads_as_utf8_replacement_text(self):
		store = InMemoryArtifactStore(default_ttl_seconds=None)
		ref = await store.write_bytes(b"abc\xffdef", kind="binary")

		result = await store.read_artifact(ref.id, limit=20)

		assert result.content == "abc\ufffddef"
		assert result.eof is True
		assert result.next_offset is None

	@pytest.mark.asyncio
	async def test_put_file_ref_does_not_copy_file_content(self, tmp_path):
		path = tmp_path / "large.log"
		path.write_text("line one\nneedle line\nlast", encoding="utf-8")
		store = InMemoryArtifactStore(default_ttl_seconds=None)

		ref = await store.register_file(
			path=str(path), metadata={"logical_path": "large.log"}, lifetime=ArtifactLifetime(run_id="run-file")
		)
		path.write_text("changed\nneedle after register", encoding="utf-8")

		assert ref.size == len(b"line one\nneedle line\nlast")
		assert (await store.read_artifact(ref.id, limit=7)).content == "changed"
		matches = await store.search_artifact(ref.id, "needle")
		assert matches[0].text == "needle after register"
		assert store.get_stats().inline_bytes == 0

	@pytest.mark.asyncio
	async def test_missing_artifact_raises_and_find_returns_none(self):
		store = InMemoryArtifactStore(default_ttl_seconds=None)

		with pytest.raises(NotFoundError):
			await store.read_artifact("missing")
		with pytest.raises(NotFoundError):
			await store.search_artifact("missing", "x")
		assert await store.find_artifact("missing") is None

	@pytest.mark.asyncio
	async def test_ttl_gc_expires_non_durable_artifacts(self):
		store = InMemoryArtifactStore(default_ttl_seconds=None)
		ref = await store.write_text(content="old", lifetime=ArtifactLifetime(expires_at=time.time() - 1))

		report = await store.collect_garbage()

		assert report.deleted == 1
		assert await store.find_artifact(ref.id) is None

	@pytest.mark.asyncio
	async def test_durable_artifact_survives_ttl_and_delete_run(self):
		store = InMemoryArtifactStore(default_ttl_seconds=None)
		ref = await store.write_text(
			content="keep", lifetime=ArtifactLifetime(run_id="run-1", durable=True, expires_at=time.time() - 1)
		)
		temp = await store.write_text(content="drop", lifetime=ArtifactLifetime(run_id="run-1"))

		await store.collect_garbage()
		await store.delete_run_artifacts("run-1")

		assert await store.find_artifact(ref.id) is not None
		assert await store.find_artifact(temp.id) is None

	@pytest.mark.asyncio
	async def test_capacity_eviction_skips_durable_when_possible(self):
		store = InMemoryArtifactStore(max_entries=2, default_ttl_seconds=None)
		durable = await store.write_text(content="durable", lifetime=ArtifactLifetime(durable=True))
		first = await store.write_text("first")
		second = await store.write_text("second")

		assert await store.find_artifact(durable.id) is not None
		assert await store.find_artifact(first.id) is None
		assert await store.find_artifact(second.id) is not None

	@pytest.mark.asyncio
	async def test_delete_removes_inline_byte_accounting(self):
		store = InMemoryArtifactStore(default_ttl_seconds=None)
		ref = await store.write_text("abcdef")
		assert store.get_stats().inline_bytes == 6

		await store.delete_artifact(ref.id)

		assert store.get_stats().inline_bytes == 0
		assert await store.find_artifact(ref.id) is None

	@pytest.mark.asyncio
	async def test_file_ref_requires_existing_file(self, tmp_path):
		store = InMemoryArtifactStore(default_ttl_seconds=None)

		with pytest.raises(NotFoundError):
			await store.register_file(os.fspath(tmp_path / "missing.txt"))
