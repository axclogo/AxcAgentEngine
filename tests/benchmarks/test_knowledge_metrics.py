"""Check retrieval scoring independently of model behavior. 独立于模型行为核对检索计分。"""

import pytest

pytest.importorskip("axc_wensuo")

from tests.benchmarks.knowledge_retrieval import budget_hit, summarize, supports


def test_evidence_requires_all_terms_in_one_alternative():
	assert supports("`ttl_days` | 0 | 表示不 过期", [["ttl_days", "不过期"]])
	assert not supports("ttl_days means days", [["ttl_days", "不过期"]])
	assert supports("Never expires", [["ttl_days", "不过期"], ["never expires"]])
	assert not supports("Any returned text", [])


def test_metrics_separate_answerable_queries_and_no_answer_returns():
	rows = [
		{"category": "paraphrase", "rank": 2, "document_hit": True, "latency_ms": [1, 3], "hits": [1, 2]},
		{"category": "identifier", "rank": None, "document_hit": True, "latency_ms": [2, 4], "hits": [1]},
		{"category": "no_answer", "rank": None, "document_hit": False, "latency_ms": [5], "hits": []},
		{"category": "no_answer", "rank": None, "document_hit": False, "latency_ms": [6], "hits": [1]},
	]
	for row in rows:
		row["evidence"] = [["proof"]]
		row["hits"] = [{"text": "proof" if item == 2 else "noise"} for item in row["hits"]]
	metrics = summarize(rows)
	assert metrics["queries"] == 2
	assert metrics["evidence_hit1"] == 0 and metrics["evidence_hit5"] == 0.5
	assert metrics["mrr5"] == 0.25 and metrics["document_hit5"] == 1
	assert metrics["no_answer_return_rate"] == 0.5
	assert metrics["p50_ms"] == 3.5 and metrics["p95_ms"] == 6
	assert metrics["evidence_hit_2000_chars"] == 0.5


def test_budget_does_not_credit_evidence_beyond_visible_text():
	row = {"evidence": [["proof"]], "hits": [{"text": "abc"}, {"text": "proof"}]}
	assert budget_hit(row, 8)
	assert not budget_hit(row, 7)
	assert not budget_hit(row, 3)
