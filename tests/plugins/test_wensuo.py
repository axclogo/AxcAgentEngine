"""Exercise the real optional WenSuo SDK and worker lifecycle. 验证真实可选文索 SDK 与线程生命周期。"""

import asyncio
import threading

import pytest

from axc_agent_engine.plugins.general.context.knowledge.host import (
	KnowledgeFilter,
	KnowledgeSearchRequest,
	WenSuoKnowledgeIndex,
)
from tests.knowledge import wensuo_models

wensuo = pytest.importorskip("axc_wensuo")
from axc_wensuo.config import Config, DenseConfig
from axc_wensuo.store import IndexLock


@pytest.fixture
def knowledge(tmp_path):
	root = tmp_path / "docs"
	root.mkdir()
	(root / "guide.md").write_text("# Guide\n\nuser_id identifies a user.\n", encoding="utf-8")
	config = Config(
		root=root,
		name="test",
		index_dir=tmp_path / "index",
		models_dir=wensuo_models(),
		threads=1,
		dense=DenseConfig(enabled=True),
	)
	return root, config


async def test_real_sdk_mapping_filters_empty_status_and_reopen(knowledge):
	root, config = knowledge
	(root / "other.md").write_text("# 香蕉\n\n香蕉种植指南。\n", encoding="utf-8")
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as index:
		request = KnowledgeSearchRequest("user_id", candidate_k=9, include_trace=True)
		response = await index.search_with_trace(request)
		assert response.ranked and response.results[0].source == "guide.md"
		assert response.trace.candidate_count == response.metadata["diagnostics"]["unique_candidates"]
		assert response.metadata["diagnostics"]["candidates"] == 9
		hit = response.results[0]
		assert hit.metadata["backend_rank"] == 1 and hit.metadata["backend_score"] == hit.score
		assert len(hit.citation["doc_sha256"]) == 64
		assert hit.citation["location"]["kind"] == "lines"
		filtered = await index.search_with_trace(
			KnowledgeSearchRequest("user_id", filters=KnowledgeFilter(source="other.md"))
		)
		assert all(hit.source == "other.md" for hit in filtered.results)
		assert filtered.metadata["missing_identifiers"] == ["user_id"]
		assert filtered.metadata["sync_status"]["incomplete"] is False
		assert filtered.metadata["score_kind"] == "rank_only"
		assert await index.search(KnowledgeSearchRequest("user_id", filters=KnowledgeFilter(source_prefix="guide")))
		assert await index.search(KnowledgeSearchRequest("user_id", filters=KnowledgeFilter(namespace="_root")))
	with wensuo.KnowledgeBase(root, config=config) as reopened:
		assert reopened.gaps().gaps == []
		assert reopened.sync_status().incomplete is False
	assert (config.index_dir / "index.sqlite").exists()


async def test_read_pages_sections_versions_and_missing_sources(knowledge):
	root, config = knowledge
	path = root / "guide.md"
	path.write_text("# Guide\n\n## Fields\n\nuser_id identifies 用户。\n\n## Operations\n\nRestart service.\n")
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as index:
		hit = (await index.search("user_id"))[0]
		args = {"document_id": hit.source, "expected_sha256": hit.citation["doc_sha256"]}
		full = await index.read_document(**args)
		first = await index.read_document(**args, max_chars=17)
		last = await index.read_document(**args, offset=first["next_offset"])
		assert first["next_offset"] == last["offset"] == 17
		assert first["text"] + last["text"] == full["text"] and last["next_offset"] is None
		assert full["document_id"] == "guide.md" and full["doc_sha256"] == args["expected_sha256"]
		assert "user_id" in full["text"] and "Restart service" in full["text"]
		section = "Guide > Fields"
		part = await index.read_document(**args, section=section)
		assert "user_id" in part["text"] and "Restart" not in part["text"]
		assert part["section"] == section and part["offset"] == 0
		assert await index.read_document(**args, section="Missing heading") is None
		end = await index.read_document(**args, offset=len(full["text"]))
		assert end["text"] == "" and end["next_offset"] is None
		path.write_text("# Guide\n\nuser_id changed.")
		with pytest.raises(wensuo.WenSuoRuntimeError, match="版本已变化"):
			await index.read_document(**args, offset=17)
		hit = (await index.search("user_id"))[0]
		args["expected_sha256"] = hit.citation["doc_sha256"]
		assert "changed" in (await index.read_document(**args))["text"]
		path.unlink()
		assert await index.read_document(**args) is None
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as reopened:
		assert await reopened.read_document(**args) is None
		assert await reopened.search("user_id") == []


async def test_read_uses_owner_thread_without_resyncing(knowledge):
	root, config = knowledge
	threads, scans = [], []

	class ObservedKB(wensuo.KnowledgeBase):
		def _auto_sync(self, *args, **kwargs):
			scans.append(True)
			return super()._auto_sync(*args, **kwargs)

		def read(self, *args, **kwargs):
			threads.append(threading.get_ident())
			assert not kwargs["options"].sync
			return super().read(*args, **kwargs)

		def close(self):
			threads.append(threading.get_ident())
			super().close()

	def factory():
		threads.append(threading.get_ident())
		return ObservedKB(root, config=config)

	async with WenSuoKnowledgeIndex(factory) as index:
		hit = (await index.search("user_id"))[0]
		before = len(scans)
		for offset in (0, 5):
			assert await index.read_document(hit.source, expected_sha256=hit.citation["doc_sha256"], offset=offset)
		assert len(scans) == before
	assert len(set(threads)) == 1 and threads[0] != threading.get_ident()
	with pytest.raises(RuntimeError, match="closed"):
		await index.read_document(hit.source, expected_sha256=hit.citation["doc_sha256"])


@pytest.mark.parametrize(
	"invalid",
	[
		{"document_id": " "},
		{"expected_sha256": ""},
		{"section": ""},
		{"section": 1},
		{"offset": -1},
		{"offset": True},
		{"max_chars": 0},
		{"max_chars": 20001},
		{"max_chars": True},
	],
)
async def test_read_invalid_inputs_fail_before_resource_creation(invalid):
	created = []
	args = {"document_id": "guide.md", "expected_sha256": "hash", **invalid}
	async with WenSuoKnowledgeIndex(lambda: created.append(True)) as index:
		with pytest.raises(ValueError):
			await index.read_document(**args)
	assert not created


@pytest.mark.parametrize(
	"filters", [KnowledgeFilter(metadata={"tenant": "one"}), KnowledgeFilter(allowed_acl_tags=["staff"])]
)
async def test_unsupported_filters_fail_before_resource_creation(knowledge, filters):
	created = []
	async with WenSuoKnowledgeIndex(lambda: created.append(True)) as index:
		with pytest.raises(ValueError, match="metadata or ACL"):
			await index.search(KnowledgeSearchRequest("user_id", filters=filters))
	assert created == []


async def test_explicit_zero_threshold_is_not_silently_removed(knowledge):
	root, config = knowledge
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as index:
		with pytest.raises(wensuo.ConfigError, match="min_score"):
			await index.search(KnowledgeSearchRequest("user_id", min_score=0.0))
		assert await index.search("user_id")


async def test_lock_and_missing_model_errors_are_explicit(knowledge):
	root, config = knowledge
	with wensuo.KnowledgeBase(root, config=config) as kb:
		kb.sync(strict=True)
	lock = IndexLock(config.index_dir)
	assert lock.acquire(0)
	try:
		async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as index:
			with pytest.raises(wensuo.SyncError) as caught:
				await index.search("user_id")
			assert caught.value.stage == "lock" and not caught.value.may_have_changes
	finally:
		lock.release()
	from dataclasses import replace

	config = replace(config, models_dir=config.index_dir / "missing-models")
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as index:
		with pytest.raises(wensuo.SyncError) as caught:
			await index.search("user_id")
		assert caught.value.stage == "model"


async def test_cancelled_waiters_and_close_keep_thread_ownership(knowledge):
	root, config = knowledge
	started, release = threading.Event(), threading.Event()
	threads, calls, closed = [], [], []

	class BlockingKB(wensuo.KnowledgeBase):
		def search(self, *args, **kwargs):
			calls.append(args[0])
			threads.append(threading.get_ident())
			started.set()
			assert release.wait(5)
			return super().search(*args, **kwargs)

		def close(self):
			threads.append(threading.get_ident())
			super().close()
			closed.append(True)

	def factory():
		threads.append(threading.get_ident())
		return BlockingKB(root, config=config)

	index = WenSuoKnowledgeIndex(factory, max_pending=1)
	first = asyncio.create_task(index.search("user_id"))
	try:
		assert await asyncio.to_thread(started.wait, 5)
		queued = asyncio.create_task(index.search("never submitted"))
		await asyncio.sleep(0)
		queued.cancel()
		with pytest.raises(asyncio.CancelledError):
			await queued
		waiting_close = asyncio.create_task(index.search("admission stopped"))
		await asyncio.sleep(0)
		first.cancel()
		with pytest.raises(asyncio.CancelledError):
			await first
		closing = asyncio.create_task(index.aclose())
		await asyncio.sleep(0)
		closing.cancel()
		with pytest.raises(asyncio.CancelledError):
			await closing
		assert not closed
	finally:
		release.set()
		await index.aclose()
	assert calls == ["user_id"] and closed == [True]
	with pytest.raises(RuntimeError, match="closed"):
		await waiting_close
	assert len(set(threads)) == 1 and threads[0] != threading.get_ident()
	with pytest.raises(RuntimeError, match="closed"):
		await index.search("user_id")
	with pytest.raises(RuntimeError, match="closed"):
		await index.__aenter__()
	with wensuo.KnowledgeBase(root, config=config) as kb:
		assert kb.sync_status().incomplete is False


@pytest.mark.parametrize("operation", ["search", "read"])
async def test_cancelled_background_failure_is_reported_on_close(knowledge, operation):
	root, config = knowledge
	started, release = threading.Event(), threading.Event()

	class FailedKB(wensuo.KnowledgeBase):
		def search(self, *args, **kwargs):
			started.set()
			assert release.wait(5)
			raise OSError("query failed after cancellation")

		def read(self, *args, **kwargs):
			return self.search(*args, **kwargs)

	index = WenSuoKnowledgeIndex(lambda: FailedKB(root, config=config))
	request = (
		index.search("user_id") if operation == "search" else index.read_document("guide.md", expected_sha256="hash")
	)
	query = asyncio.create_task(request)
	try:
		assert await asyncio.to_thread(started.wait, 5)
		query.cancel()
		with pytest.raises(asyncio.CancelledError):
			await query
	finally:
		release.set()
		with pytest.raises(ExceptionGroup, match="background") as caught:
			await index.aclose()
	assert str(caught.value.exceptions[0]) == "query failed after cancellation"


async def test_factory_failure_and_invalid_lifecycle_contracts():
	def factory():
		raise OSError("cannot open index")

	with pytest.raises(ValueError):
		WenSuoKnowledgeIndex(factory, max_pending=0)
	with pytest.raises(TypeError):
		WenSuoKnowledgeIndex(None)
	async with WenSuoKnowledgeIndex(factory) as index:
		with pytest.raises(OSError, match="cannot open"):
			await index.search("query")
		with pytest.raises(RuntimeError, match="creating event loop"):
			await asyncio.to_thread(lambda: asyncio.run(index.search("query")))


async def test_close_failure_retains_owner_thread_for_retry(knowledge):
	root, config = knowledge
	closes = []

	class RetryCloseKB(wensuo.KnowledgeBase):
		def close(self):
			closes.append(threading.get_ident())
			if len(closes) == 1:
				raise OSError("close unavailable")
			super().close()

	index = WenSuoKnowledgeIndex(lambda: RetryCloseKB(root, config=config))
	await index.search("user_id")
	with pytest.raises(ExceptionGroup, match="close failed"):
		await index.aclose()
	await index.aclose()
	assert len(closes) == 2 and closes[0] == closes[1]


async def test_wensuo_mode_rejects_disabled_bge(knowledge):
	from dataclasses import replace

	root, config = knowledge
	config = replace(config, dense=DenseConfig(enabled=False))
	async with WenSuoKnowledgeIndex(lambda: wensuo.KnowledgeBase(root, config=config)) as index:
		for _ in range(2):
			with pytest.raises(ValueError, match="dense.enabled=true"):
				await index.search("user_id")
