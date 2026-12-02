"""Exact request-only deduplication, never candidate repair. 仅对请求精确去重，不修复候选。"""

from copy import deepcopy

import pytest

from axc_agent_engine.plugins.runtime.task_runtime.domain.context_encoding import decode_context, encode_context
from axc_agent_engine.plugins.runtime.task_runtime.errors import InvalidTaskError, TaskError
from axc_agent_engine.plugins.runtime.task_runtime.models import CandidateOutput
from axc_agent_engine.plugins.runtime.task_runtime.schema import canonical_json, content_hash


def test_requirement_versions_and_evidence_roundtrip_without_loss() -> None:
	v1 = {"revision": 1, "source_text": "优惠 100 分。\n" + "禁止增加额外条件。\n" * 180, "hash": "a" * 64}
	v2 = {**v1, "revision": 2, "source_text": v1["source_text"].replace("100", "80"), "hash": "b" * 64}
	evidence = {"artifact_id": "artifact", "producer_attempt_id": "attempt", "content_hash": "c" * 64}
	original = {
		"requirements": [v2],
		"history": [v1],
		"dependencies": [
			{
				"requirement_sources": [v2],
				"status": "accepted",
				"verifications": [{"passed": True, "evidence": evidence}],
			}
		],
		"artifact": evidence,
	}
	encoded = encode_context(original)
	assert len(canonical_json(encoded).encode()) < len(canonical_json(original).encode()) // 2
	assert "$context_ref" in canonical_json(encoded) and "$context_text" in canonical_json(encoded)
	assert decode_context(encoded) == original
	assert content_hash(decode_context(encoded)) == content_hash(original)
	assert original["requirements"][0]["source_text"].startswith("优惠 80 分。")


@pytest.mark.parametrize("key", ["$context_ref", "$context_literal", "$context_text"])
def test_reserved_application_keys_are_escaped_without_interpretation(key: str) -> None:
	original = {"a": {key: "user data " * 50}, "b": {key: "user data " * 50}}
	assert decode_context(encode_context(original)) == original


def test_external_references_use_only_the_supplied_request_document() -> None:
	base = {"requirements": [{"source_text": "精确费用，不得浮点。" * 100, "revision": 2}]}
	original = {"sources": deepcopy(base["requirements"])}
	encoded = encode_context(original, {"task_context": base})
	assert encoded == {"sources": {"$context_ref": "task_context#/requirements"}}
	assert decode_context(encoded, {"task_context": base}) == original
	with pytest.raises(TaskError, match="Unknown context reference document"):
		decode_context(encoded)


def test_pointer_escaping_and_detached_references() -> None:
	value = {"原文": "完整原文。" * 100}
	original = {"a/~": value, "b": value}
	encoded = encode_context(original)
	assert encoded["b"] == {"$context_ref": "#/a~1~0"}
	decoded = decode_context(encoded)
	assert decoded == original
	decoded["b"]["原文"] = "changed"
	assert decoded["a/~"] == original["a/~"]


@pytest.mark.parametrize(
	"ref", ["#/absent", "#/array/-1", "#/array/01", "#/array/4", "#broken", "https://external/#/x", 3]
)
def test_invalid_references_fail_explicitly(ref: str | int) -> None:
	with pytest.raises(TaskError):
		decode_context({"array": [0], "value": {"$context_ref": ref}})


def test_cyclic_references_are_rejected() -> None:
	with pytest.raises(TaskError, match="cyclic"):
		decode_context({"a": {"$context_ref": "#/b"}, "b": {"$context_ref": "#/a"}})


@pytest.mark.parametrize("source", ["a\r\na\r\na\r\n", "首行\n" + "原文\n" * 100 + "末行", "原文", ""])
def test_text_keeps_line_endings_and_final_newline(source: str) -> None:
	assert decode_context(encode_context({"source": source})) == {"source": source}


@pytest.mark.parametrize(
	"parts",
	[
		None,
		[1],
		[{"text": "x", "repeat": 0}],
		[{"text": "x", "repeat": True}],
		[{"text": 1, "repeat": 2}],
		[{"text": "字", "repeat": 1000000}],
	],
)
def test_invalid_or_oversized_text_expansion_fails(parts: object) -> None:
	with pytest.raises(TaskError):
		decode_context({"$context_text": parts})


def test_context_reference_cannot_be_submitted_as_artifact() -> None:
	with pytest.raises(InvalidTaskError):
		CandidateOutput.model_validate_json(
			canonical_json(
				{
					"output": {},
					"completed_requirements": [],
					"artifacts": [{"$context_ref": "task_context#/inputs/0/reference"}],
				}
			)
		)
