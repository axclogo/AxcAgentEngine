"""Verify contract snapshots detect public changes only. 验证快照只捕获公开契约变化。"""

import dataclasses
import json
from enum import Enum

from axc_agent_engine import host
from tests.public.test_facade_contract import public_contract


def test_implementation_module_move_does_not_change_public_contract(monkeypatch):
	before = public_contract()
	monkeypatch.setattr(host.TaskStore, "__module__", "implementation.moved")
	monkeypatch.setattr(host.TaskResources, "__module__", "implementation.reorganized")
	assert public_contract() == before
	serialized = json.dumps(before)
	assert "axc_agent_engine." not in serialized
	assert " at 0x" not in serialized


def test_all_public_function_parameters_are_frozen(monkeypatch):
	before = public_contract()

	def changed_function(value: object, *, required_flag: bool) -> str:
		return str(value)

	monkeypatch.setattr(host, "canonical_json", changed_function)
	after = public_contract()
	assert after != before
	assert after["functions"]["canonical_json"]["parameters"][1] == {
		"name": "required_flag",
		"kind": "KEYWORD_ONLY",
		"type": "bool",
	}


def test_public_dto_fields_and_enum_values_are_frozen(monkeypatch):
	before = public_contract()
	changed_dto = dataclasses.make_dataclass("RunCancellation", [("new_required_field", str)])
	changed_enum = Enum("EffectResolution", {"NEW_RESOLUTION": "new_value"})
	monkeypatch.setattr(host, "RunCancellation", changed_dto)
	monkeypatch.setattr(host, "EffectResolution", changed_enum)
	after = public_contract()
	assert after["data"]["RunCancellation"] != before["data"]["RunCancellation"]
	assert after["data"]["RunCancellation"]["new_required_field"]["required"] is True
	assert after["enums"]["EffectResolution"] == {"NEW_RESOLUTION": "new_value"}
