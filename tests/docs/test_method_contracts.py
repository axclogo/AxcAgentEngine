"""Require per-entry documentation, including adapter and DTO methods. 要求适配器与 DTO 方法逐入口文档。"""

import inspect
import re
from enum import Enum
from pathlib import Path
from typing import is_typeddict

from pydantic import BaseModel

from axc_agent_engine import host
from axc_agent_engine.extensions.base import BasePlugin
from tests.public.test_facade_contract import PUBLIC_INTERFACES

ROOT = Path(__file__).resolve().parents[2]
DATA_METHODS = {"model_validate", "model_validate_json", "model_copy", "model_dump", "model_dump_json"}
CALLBACKS = {"TaskAgentResolver.__call__", "Verifier.__call__", "TaskRunOptionsFactory.__call__"}
SPECIAL_METHODS = {"PluginRegistry.__contains__", "InteractionChannel.__aiter__", "InteractionChannel.__anext__"}


def _class_entries(name, cls):
	"""Exclude language/library helpers, retaining callable host operations. 排除语言/库辅助方法，保留宿主操作。"""
	if is_typeddict(cls) or issubclass(cls, (Enum, BasePlugin)):
		return set()
	if issubclass(cls, BaseException):
		return {f"{name}.close"} if "close" in cls.__dict__ else set()
	properties = {
		f"{name}.{key}"
		for key, value in inspect.getmembers(cls)
		if isinstance(value, property) and not key.startswith(("_", "model_"))
	}
	if issubclass(cls, BaseModel):
		return properties | {f"{name}.{method}" for method in DATA_METHODS | {"__init__"}}
	entries = {f"{name}.{key}" for key, value in inspect.getmembers(cls) if not key.startswith("_") and callable(value)}
	if "__init__" in cls.__dict__ and not getattr(cls, "_is_protocol", False):
		entries.add(f"{name}.__init__")
	return entries | properties


def _public_entries():
	"""Discover ordinary facade entry points rather than export names alone. 从门面发现日常入口，不仅枚举导出名称。"""
	entries = CALLBACKS | SPECIAL_METHODS
	for name in host.__all__:
		value = getattr(host, name)
		if inspect.isclass(value):
			entries |= _class_entries(name, value)
		elif inspect.isfunction(value):
			entries.add(name)
	return entries


def test_each_public_method_has_reviewed_contract():
	text = (ROOT / "docs/API_COVERAGE.md").read_text()
	rows = re.findall(r"^\| `([\w.]+)` \| \[([^]]+)\]\(([^)]+)\) \| \[x\] \|$", text, re.MULTILINE)
	documented = {entry for entry, _, _ in rows}
	assert len(rows) == len(documented), "Duplicate method audit entries"
	assert documented == _public_entries(), (
		"missing",
		_public_entries() - documented,
		"stale",
		documented - _public_entries(),
	)
	for interface in PUBLIC_INTERFACES:
		assert _class_entries(interface, getattr(host, interface)) <= documented
	for entry, _, target in rows:
		path, anchor = target.split("#", 1)
		contract = (ROOT / "docs" / path).read_text()
		assert f'id="{anchor}"' in contract, (entry, target)


def test_data_and_development_boundaries_are_explicit():
	text = (ROOT / "docs/SDK.md").read_text()
	for phrase in ("KeyError", "Pydantic", "model_construct", "TypedDict", "插件开发契约", "副作用"):
		assert phrase in text
