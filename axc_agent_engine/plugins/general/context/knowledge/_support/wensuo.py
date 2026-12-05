"""Host-owned WenSuo resource with thread affinity. 宿主持有的文索线程绑定资源。"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Self

from .retrieval import KnowledgeSearchRequest, KnowledgeSearchResponse, RetrievalResult, normalize_search_request
from .wensuo_mapping import search_options, search_response


class WenSuoKnowledgeIndex:
	"""Create, query and close the factory resource on one worker. 在单个工作线程创建、查询和关闭工厂资源。"""

	mode = "WenSuo-BGE"

	def __init__(self, factory: Callable[[], Any], *, max_pending: int = 8) -> None:
		if not callable(factory):
			raise TypeError("factory must create an axc_wensuo.KnowledgeBase")
		if type(max_pending) is not int or max_pending <= 0:
			raise ValueError("max_pending must be a positive integer")
		self._loop = asyncio.get_running_loop()
		self._factory = factory
		self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="knowledge-wensuo")
		self._slots = asyncio.Semaphore(max_pending)
		self._kb: Any = None
		self._closed = False
		self._closing: asyncio.Task | None = None
		self._detached: set[asyncio.Future] = set()
		self._background_errors: list[BaseException] = []

	def _check_loop(self) -> None:
		if asyncio.get_running_loop() is not self._loop:
			raise RuntimeError("WenSuoKnowledgeIndex must be used on its creating event loop")

	def _search(self, request: KnowledgeSearchRequest) -> KnowledgeSearchResponse:
		options = search_options(request)
		result = self._resource().search(request.query, top_k=request.top_k, options=options)
		return search_response(result, request.include_trace)

	def _resource(self) -> Any:
		if self._kb is None:
			self._kb = self._factory()
		if not self._kb.config.dense.enabled:
			raise ValueError("WenSuo-BGE requires dense.enabled=true; select External-Embedding for another model")
		return self._kb

	async def search_with_trace(
		self, request: KnowledgeSearchRequest | str, top_k: int = 5, candidate_k: int = 30
	) -> KnowledgeSearchResponse:
		request = normalize_search_request(request, top_k, candidate_k)
		return await self._run(partial(self._search, request))

	async def _run(self, operation: Callable[[], Any]) -> Any:
		self._check_loop()
		if self._closed:
			raise RuntimeError("WenSuoKnowledgeIndex is closed")
		await self._slots.acquire()
		if self._closed:
			self._slots.release()
			raise RuntimeError("WenSuoKnowledgeIndex is closed")
		future = asyncio.wrap_future(self._executor.submit(operation))
		future.add_done_callback(lambda _done: self._slots.release())
		try:
			return await asyncio.shield(future)
		except asyncio.CancelledError:
			self._detached.add(future)
			future.add_done_callback(self._observe_detached)
			raise

	async def search(
		self, request: KnowledgeSearchRequest | str, top_k: int = 5, candidate_k: int = 30
	) -> list[RetrievalResult]:
		return (await self.search_with_trace(request, top_k, candidate_k)).results

	async def read_document(
		self,
		document_id: str,
		*,
		expected_sha256: str,
		section: str | None = None,
		offset: int = 0,
		max_chars: int = 20000,
	) -> dict[str, Any] | None:
		from axc_wensuo import ReadOptions

		if not isinstance(document_id, str) or not document_id.strip():
			raise ValueError("document_id must be nonempty")
		if not isinstance(expected_sha256, str) or not expected_sha256.strip():
			raise ValueError("expected_sha256 must be the search citation's document hash")
		if section is not None and (not isinstance(section, str) or not section.strip()):
			raise ValueError("section must be a nonempty heading path or None")
		if type(offset) is not int or offset < 0:
			raise ValueError("offset must be a nonnegative integer")
		if type(max_chars) is not int or not 1 <= max_chars <= 20000:
			raise ValueError("max_chars must be an integer between 1 and 20000")
		options = ReadOptions(offset=offset, max_chars=max_chars, sync=False, expected_sha256=expected_sha256)
		return await self._run(partial(self._read, document_id, section, options))

	def _read(self, document_id: str, section: str | None, options: Any) -> dict[str, Any] | None:
		result = self._resource().read(document_id, section=section, options=options)
		if result is None:
			return None
		return {
			"document_id": result.doc_id,
			"title": result.doc_title,
			"namespace": result.scope,
			"doc_sha256": result.doc_sha256,
			"section": section,
			"text": result.text,
			"offset": result.offset,
			"next_offset": result.next_offset,
		}

	def _observe_detached(self, future: asyncio.Future) -> None:
		"""Keep failures from cancelled waiters observable. 保留已取消等待者对应的后台失败。"""
		self._detached.remove(future)
		error = future.exception()
		if error is not None:
			self._background_errors.append(error)

	def _close(self) -> None:
		if self._kb is not None:
			self._kb.close()
			self._kb = None

	async def _shutdown(self) -> None:
		outcomes = await asyncio.gather(asyncio.wrap_future(self._executor.submit(self._close)), return_exceptions=True)
		close_errors = [item for item in outcomes if isinstance(item, BaseException)]
		if close_errors:
			self._closing = None
		else:
			await asyncio.to_thread(self._executor.shutdown, wait=True)
		await asyncio.gather(*self._detached, return_exceptions=True)
		errors = self._background_errors + close_errors
		self._background_errors.clear()
		if errors:
			raise BaseExceptionGroup("WenSuo background operation or close failed", errors)

	async def aclose(self) -> None:
		self._check_loop()
		if self._closing is None:
			self._closed = True
			self._closing = asyncio.create_task(self._shutdown())
		await asyncio.shield(self._closing)

	async def __aenter__(self) -> Self:
		self._check_loop()
		if self._closed:
			raise RuntimeError("WenSuoKnowledgeIndex is closed")
		return self

	async def __aexit__(self, *exc_info: object) -> None:
		await self.aclose()
