"""Compare real BGE retrieval on frozen project documents. 在冻结项目文档上比较真实 BGE 检索。"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import platform
import random
import re
import resource
import shutil
import statistics
import subprocess
import sys
import time
from dataclasses import replace
from importlib.metadata import version
from pathlib import Path

from axc_wensuo import KnowledgeBase
from axc_wensuo.config import Config, DenseConfig
from axc_wensuo.dense import Embedder
from axc_wensuo.embedder_meta import MODEL_FILES, MODEL_NAME

from axc_agent_engine.plugins.general.context.knowledge.host import (
	ExternalEmbeddingKnowledgeIndex,
	KnowledgeSearchRequest,
	LocalFileIngestionPipeline,
	SemanticChunker,
	WenSuoKnowledgeIndex,
)

ROOT = Path(__file__).resolve().parents[2]
MODES = ("external_bge", "wensuo_bge", "wensuo_dense")


def normalize(text):
	return re.sub(r"\s|`", "", text).lower()


def supports(text, evidence):
	text = normalize(text)
	return any(all(normalize(term) in text for term in group) for group in evidence)


def budget_hit(row, max_chars=2000):
	for hit in row["hits"]:
		text = hit["text"][:max_chars]
		if supports(text, row["evidence"]):
			return True
		max_chars -= len(text)
		if max_chars == 0:
			break
	return False


def snapshot(out):
	corpus = out / "corpus"
	corpus.mkdir(parents=True)
	paths = sorted([*ROOT.glob("docs/*.md"), *ROOT.glob("axc_agent_engine/plugins/**/README.zh-CN.md")])
	manifest = {}
	for path in paths:
		relative = path.relative_to(ROOT)
		target = corpus / relative
		target.parent.mkdir(parents=True, exist_ok=True)
		shutil.copyfile(path, target)
		manifest[str(relative)] = hashlib.sha256(target.read_bytes()).hexdigest()
	queries = json.loads(Path(__file__).with_name("knowledge_queries.json").read_text())
	texts = {str(path.relative_to(corpus)): path.read_text() for path in corpus.rglob("*.md")}
	for query in queries:
		query["relevant_docs"] = [name for name, text in texts.items() if supports(text, query["evidence"])]
		if query["evidence"] and not query["relevant_docs"]:
			raise ValueError(f"Evidence absent from corpus: {query['id']}: {query['evidence']}")
	(out / "queries.json").write_text(json.dumps(queries, ensure_ascii=False, indent=2))
	(out / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2))
	return {
		"files": len(paths),
		"chars": sum(map(len, texts.values())),
		"sha256": hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest(),
	}


class QueryEmbedding:
	"""Use BGE query instructions and precomputed document vectors. 使用 BGE 查询指令及预先计算的文档向量。"""

	def __init__(self, embedder):
		self.embedder = embedder

	async def embed(self, texts):
		return [self.embedder.encode_query(text).tolist() for text in texts]


class DenseOnlyKB(KnowledgeBase):
	"""Isolate dense recall without changing production defaults. 隔离向量召回，不修改生产默认值。"""

	def search(self, query, *, top_k=5, options=None):
		return super().search(query, top_k=top_k, options=replace(options, mode="dense"))


def config_for(args):
	return Config(
		root=args.out / "corpus",
		name="benchmark",
		index_dir=args.out / f"index-{args.mode}",
		models_dir=args.models_dir,
		threads=args.threads,
		dense=DenseConfig(enabled=True),
	)


async def build_engine(args):
	pipeline = LocalFileIngestionPipeline(
		chunker=SemanticChunker(max_chunk_size=512, chunk_overlap=50), workspace=str(args.out / "corpus")
	)
	ingested = pipeline.ingest([str(args.out / "corpus")])
	if ingested.errors:
		raise RuntimeError(ingested.errors)
	embedder = Embedder(args.models_dir / MODEL_NAME, threads=args.threads)
	vectors = embedder.encode_documents([doc.text for doc in ingested.documents]).tolist()
	embedding = QueryEmbedding(embedder)
	index = ExternalEmbeddingKnowledgeIndex(embedding_client=embedding)
	index.set_documents(ingested.documents, embeddings=vectors)
	return index, len(ingested.documents)


def summarize(rows):
	answerable = [row for row in rows if row["category"] != "no_answer"]
	absent = [row for row in rows if row["category"] == "no_answer"]
	latencies = [ms for row in rows for ms in row["latency_ms"]]
	return {
		"queries": len(answerable),
		"evidence_hit1": statistics.mean(row["rank"] == 1 for row in answerable),
		"evidence_hit5": statistics.mean(row["rank"] is not None for row in answerable),
		"mrr5": statistics.mean(1 / row["rank"] if row["rank"] else 0 for row in answerable),
		"document_hit5": statistics.mean(row["document_hit"] for row in answerable),
		"evidence_hit_2000_chars": statistics.mean(budget_hit(row) for row in answerable),
		"mean_returned_chars": statistics.mean(sum(len(hit["text"]) for hit in row["hits"]) for row in answerable),
		"no_answer_return_rate": statistics.mean(bool(row["hits"]) for row in absent) if absent else None,
		"p50_ms": statistics.median(latencies),
		"p95_ms": sorted(latencies)[min(len(latencies) - 1, int(len(latencies) * 0.95))],
	}


def hit_record(hit, corpus):
	source = hit.source
	if Path(source).is_absolute():
		source = str(Path(source).relative_to(corpus))
	return {"source": source, "text": hit.text, "score": hit.score, "citation": hit.citation, "metadata": hit.metadata}


async def query_rounds(index, args, queries):
	rows = {query["id"]: {**query, "latency_ms": []} for query in queries}
	for round_index in range(args.rounds):
		ordered = list(queries)
		random.Random(20261204 + round_index).shuffle(ordered)
		for query in ordered:
			start = time.perf_counter()
			response = await index.search_with_trace(KnowledgeSearchRequest(query["query"], top_k=5, candidate_k=30))
			elapsed = (time.perf_counter() - start) * 1000
			row = rows[query["id"]]
			row["latency_ms"].append(elapsed)
			if round_index == 0:
				row["hits"] = [hit_record(hit, args.out / "corpus") for hit in response.results]
				row["rank"] = next(
					(i for i, hit in enumerate(response.results, 1) if supports(hit.text, query["evidence"])), None
				)
				row["document_hit"] = any(hit["source"] in query["relevant_docs"] for hit in row["hits"])
		print(f"{args.mode}: query round {round_index + 1}/{args.rounds}", flush=True)
	return list(rows.values())


async def lifecycle(index, args, queries):
	if not args.mode.startswith("wensuo"):
		return {"persistent_restart": "not provided by the in-memory index"}
	probe = args.out / "corpus" / "benchmark-probe.md"
	try:
		probe.write_text("# 临时版本探针\n\nbenchmark_probe_73921 已新增。")
		start = time.perf_counter()
		hits = await index.search("benchmark_probe_73921")
		added = (time.perf_counter() - start) * 1000
		hit = next(hit for hit in hits if hit.source == probe.name)
		start = time.perf_counter()
		assert await index.read_document(hit.source, expected_sha256=hit.citation["doc_sha256"])
		read_ms = (time.perf_counter() - start) * 1000
		probe.write_text("# 临时版本探针\n\nbenchmark_probe_73921 已更新。")
		start = time.perf_counter()
		hits = await index.search("benchmark_probe_73921")
		updated = (time.perf_counter() - start) * 1000
		assert any("已更新" in hit.text for hit in hits if hit.source == probe.name)
	finally:
		probe.unlink(missing_ok=True)
	start = time.perf_counter()
	hits = await index.search("benchmark_probe_73921")
	deleted = (time.perf_counter() - start) * 1000
	assert all(hit.source != probe.name for hit in hits)
	await index.aclose()
	start = time.perf_counter()
	async with make_wensuo(args) as reopened:
		assert await reopened.search(queries[0]["query"])
	return {
		"add_query_ms": added,
		"update_query_ms": updated,
		"delete_query_ms": deleted,
		"read_ms": read_ms,
		"reopen_first_query_ms": (time.perf_counter() - start) * 1000,
	}


def make_wensuo(args):
	config = config_for(args)
	factory = DenseOnlyKB if args.mode == "wensuo_dense" else KnowledgeBase
	return WenSuoKnowledgeIndex(lambda: factory(config.root, config=config))


async def worker(args):
	queries = json.loads((args.out / "queries.json").read_text())
	start = time.perf_counter()
	chunks = None
	if args.mode.startswith("external"):
		index, chunks = await build_engine(args)
	else:
		index = make_wensuo(args)
	try:
		await index.search(queries[0]["query"])
		cold = time.perf_counter() - start
		print(f"{args.mode}: cold build+first query {cold:.3f}s", flush=True)
		rows = await query_rounds(index, args, queries)
		checks = await lifecycle(index, args, queries)
	finally:
		if args.mode.startswith("wensuo"):
			await index.aclose()
	stats = {
		"summary": summarize(rows),
		"cold_seconds": cold,
		"lifecycle": checks,
		"peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
		/ (1024**2 if sys.platform == "darwin" else 1024),
	}
	if args.mode.startswith("wensuo"):
		with KnowledgeBase(config_for(args).root, config=config_for(args)) as kb:
			chunks = kb.doctor().chunks
		stats["index_bytes"] = sum(p.stat().st_size for p in config_for(args).index_dir.rglob("*") if p.is_file())
	stats["chunks"] = chunks
	stats["categories"] = {
		category: summarize([row for row in rows if row["category"] == category])
		for category in ("identifier", "paraphrase", "cross_language")
	}
	stats["rows"] = rows
	(args.out / f"{args.mode}.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2))


def metadata(args):
	models = {}
	for name, expected in MODEL_FILES.items():
		path = args.models_dir / MODEL_NAME / name
		actual = hashlib.sha256(path.read_bytes()).hexdigest()
		if actual != expected:
			raise ValueError(f"Model checksum mismatch: {path}")
		models[name] = {"sha256": actual, "bytes": path.stat().st_size}
	return {
		"wensuo": version("axc-wensuo"),
		"onnxruntime": version("onnxruntime"),
		"numpy": version("numpy"),
		"python": sys.version,
		"platform": platform.platform(),
		"cpu_count": os.cpu_count(),
		"threads": args.threads,
		"models": models,
		"top_k": 5,
		"candidate_k": 30,
		"rounds": args.rounds,
		"corpus": snapshot(args.out),
	}


def main():
	parser = argparse.ArgumentParser(description=__doc__)
	parser.add_argument("--out", type=Path, required=True)
	parser.add_argument("--models-dir", type=Path, default=Path.home() / ".cache/wensuo/models")
	parser.add_argument("--threads", type=int, default=2)
	parser.add_argument("--rounds", type=int, default=3)
	parser.add_argument("--mode", choices=MODES)
	args = parser.parse_args()
	args.out = args.out.resolve()
	if args.mode:
		asyncio.run(worker(args))
		return
	args.out.mkdir(parents=True, exist_ok=False)
	meta = metadata(args)
	(args.out / "metadata.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2))
	for mode in MODES:
		subprocess.run(
			[
				sys.executable,
				"-m",
				"tests.benchmarks.knowledge_retrieval",
				"--out",
				str(args.out),
				"--models-dir",
				str(args.models_dir),
				"--threads",
				str(args.threads),
				"--rounds",
				str(args.rounds),
				"--mode",
				mode,
			],
			check=True,
			cwd=ROOT,
		)
	results = {mode: json.loads((args.out / f"{mode}.json").read_text()) for mode in MODES}
	(args.out / "results.json").write_text(
		json.dumps({"metadata": meta, "modes": results}, ensure_ascii=False, indent=2)
	)
	print(json.dumps({mode: value["summary"] for mode, value in results.items()}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
	main()
