"""Graph source ingestion through shared service writes. 通过共享服务写入导入图来源。"""

import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from ._config import GraphConfig

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class GraphSourceAccess:
	"""Source parsing and validated graph writes. 来源解析与经过校验的图写入。"""

	read_source: Callable[[str], tuple[list[dict], list[dict]]]
	upsert_entity: Callable[[dict[str, Any]], dict[str, Any]]
	upsert_relation: Callable[[dict[str, Any]], dict[str, Any]]


class GraphSourceLoader:
	def __init__(self, config: GraphConfig, load_errors: list[dict[str, Any]], sources: GraphSourceAccess) -> None:
		self._config = config
		self._load_errors = load_errors
		self._sources = sources

	def load(self) -> dict[str, Any]:
		self._load_errors.clear()
		loaded_entities = loaded_relations = 0
		for source in self._config.sources:
			if not os.path.exists(os.path.realpath(source)):
				self._fail({"source": source, "error": "source not found"})
			entities, relations = self._sources.read_source(os.path.realpath(source))
			external_names = self._load_entities(source, entities)
			self._load_relations(source, relations, external_names)
			loaded_entities += len(entities)
			loaded_relations += len(relations)
		stats = {"entities": loaded_entities, "relations": loaded_relations, "sources": len(self._config.sources)}
		logger.info("[graph] Loaded %s entities, %s relations", loaded_entities, loaded_relations)
		return stats

	def _load_entities(self, source: str, entities: list[dict]) -> dict[str, str]:
		external_names = {}
		for item in entities:
			payload = self._write(
				self._sources.upsert_entity,
				{
					"name": item.get("name", ""),
					"entity_type": item.get("type") or item.get("entity_type") or "concept",
					"aliases": item.get("aliases", []),
					"description": item.get("description", ""),
					"metadata": {"external_id": str(item.get("id", "")), "source": source},
				},
				source,
			)
			if item.get("id"):
				external_names[str(item["id"])] = payload["entity"]["name"]
		return external_names

	def _load_relations(self, source: str, relations: list[dict], external_names: dict[str, str]) -> None:
		for item in relations:
			endpoints = {
				key: item.get(key)
				or item.get(f"{key}_name")
				or external_names.get(str(item.get(f"{key}_id", "")), item.get(f"{key}_id", ""))
				for key in ("source", "target")
			}
			self._write(
				self._sources.upsert_relation,
				{
					**endpoints,
					"relation_type": item.get("relation_type", "RELATED_TO"),
					"description": item.get("description", ""),
					"source_memory_id": str(item.get("source_memory_id", "")),
					"metadata": {"external_id": str(item.get("id", "")), "data_source": source},
				},
				source,
			)

	def _write(self, operation: Callable[[dict], dict], args: dict, source: str) -> dict:
		try:
			return operation(args)
		except ValueError as error:
			self._load_errors.append({"source": source, "error": str(error)})
			raise

	def _fail(self, error: dict[str, Any]) -> None:
		self._load_errors.append(error)
		raise ValueError(str(error))
