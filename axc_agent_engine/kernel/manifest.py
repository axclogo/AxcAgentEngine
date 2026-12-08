"""Declarative plugin metadata with strict parsing. 严格解析的声明式插件元数据。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]*\Z")
_VERSION = re.compile(r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\Z")
_PACKAGE_FIELDS = {"schema_version", "id", "name", "name_en", "description", "description_en", "version", "entrypoints"}
_ENTRY_FIELDS = {"id", "dependencies", "provides", "requires"}


class ManifestError(ValueError):
	"""The manifest has an unsupported or invalid declaration. 清单包含不支持或不合法的声明。"""


def _fields(value: object, expected: set[str], label: str) -> Mapping[str, object]:
	if not isinstance(value, Mapping):
		raise ManifestError(f"{label} must be an object")
	missing = expected - value.keys()
	unknown = value.keys() - expected
	if missing or unknown:
		raise ManifestError(f"{label} fields: missing={sorted(missing)}, unknown={sorted(unknown, key=repr)}")
	return value


def _text(value: object, label: str) -> str:
	if not isinstance(value, str) or not value.strip():
		raise ManifestError(f"{label} must be a nonempty string")
	return value


def _identifier(value: object, label: str) -> str:
	text = _text(value, label)
	if not _ID.fullmatch(text):
		raise ManifestError(f"{label} must be an identifier")
	return text


def _identifiers(value: object, label: str) -> tuple[str, ...]:
	if not isinstance(value, list):
		raise ManifestError(f"{label} must be an array")
	result = tuple(_identifier(item, label) for item in value)
	if len(result) != len(set(result)):
		raise ManifestError(f"{label} contains duplicate identifiers")
	return result


def _metadata(value: Mapping[str, object]) -> None:
	if type(value["schema_version"]) is not int or value["schema_version"] != 1:
		raise ManifestError("Only manifest schema_version 1 is supported")
	_identifier(value["id"], "id")
	_text(value["name"], "name")
	_text(value["name_en"], "name_en")
	_text(value["description"], "description")
	_text(value["description_en"], "description_en")
	if not _VERSION.fullmatch(_text(value["version"], "version")):
		raise ManifestError("version must be three nonnegative integers without leading zeroes")


def _entry(value: object) -> Mapping[str, object]:
	entry = _fields(value, _ENTRY_FIELDS, "entrypoint")
	identifier = _identifier(entry["id"], "entrypoint.id")
	dependencies = _identifiers(entry["dependencies"], "dependencies")
	if identifier in dependencies:
		raise ManifestError(f"Plugin {identifier} cannot depend on itself")
	provided = _identifiers(entry["provides"], "provides")
	required = _identifiers(entry["requires"], "requires")
	if set(provided) & set(required):
		raise ManifestError("An interface cannot appear in both provides and requires")
	return entry


@dataclass(frozen=True)
class PluginManifest:
	"""Validated identity and interfaces for one package entry. 一个包入口的有效身份和接口声明。"""

	package_id: str
	id: str
	name: str
	name_en: str
	description: str
	description_en: str
	version: str
	schema_version: int
	entrypoint: str
	dependencies: tuple[str, ...]
	provides: tuple[str, ...]
	requires: tuple[str, ...]

	def __post_init__(self) -> None:
		_metadata(
			{
				"schema_version": self.schema_version,
				"id": self.package_id,
				"name": self.name,
				"name_en": self.name_en,
				"description": self.description,
				"description_en": self.description_en,
				"version": self.version,
			}
		)
		_identifier(self.entrypoint, "entrypoint name")
		for name in ("dependencies", "provides", "requires"):
			if not isinstance(getattr(self, name), tuple):
				raise ManifestError(f"Validated {name} must be an immutable tuple")
		_entry(
			{
				"id": self.id,
				"dependencies": list(self.dependencies),
				"provides": list(self.provides),
				"requires": list(self.requires),
			}
		)


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
	result = {}
	for key, value in pairs:
		if key in result:
			raise ManifestError(f"Duplicate JSON key: {key}")
		result[key] = value
	return result


def parse_manifest(value: Mapping[str, object] | str, entrypoint: str) -> PluginManifest:
	"""Parse data without importing or executing plugin code. 解析数据，不导入或执行插件代码。"""
	_identifier(entrypoint, "selected entrypoint")
	if isinstance(value, str):
		try:
			value = json.loads(value, object_pairs_hook=_unique_object)
		except json.JSONDecodeError as error:
			raise ManifestError(f"Invalid manifest JSON: {error}") from error
	package = _fields(value, _PACKAGE_FIELDS, "manifest")
	_metadata(package)
	entries = package["entrypoints"]
	if not isinstance(entries, Mapping) or not entries:
		raise ManifestError("entrypoints must be a nonempty object")
	identities: set[str] = set()
	for label, declaration in entries.items():
		_identifier(label, "entrypoint name")
		entry = _entry(declaration)
		identifier = _identifier(entry["id"], "entrypoint.id")
		if identifier in identities:
			raise ManifestError(f"Duplicate entrypoint ID: {identifier}")
		identities.add(identifier)
	if entrypoint not in entries:
		raise ManifestError(f"Manifest has no entrypoint: {entrypoint}")
	selected = _entry(entries[entrypoint])
	return PluginManifest(
		package_id=_identifier(package["id"], "id"),
		id=_identifier(selected["id"], "entrypoint.id"),
		name=_text(package["name"], "name"),
		name_en=_text(package["name_en"], "name_en"),
		description=_text(package["description"], "description"),
		description_en=_text(package["description_en"], "description_en"),
		version=_text(package["version"], "version"),
		schema_version=1,
		entrypoint=entrypoint,
		dependencies=_identifiers(selected["dependencies"], "dependencies"),
		provides=_identifiers(selected["provides"], "provides"),
		requires=_identifiers(selected["requires"], "requires"),
	)


def load_manifest(path: str | Path, entrypoint: str) -> PluginManifest:
	"""Load one explicit JSON file; no executable paths are supported. 读取明确的 JSON 文件，不支持可执行入口路径。"""
	return parse_manifest(Path(path).read_text(encoding="utf-8"), entrypoint)
