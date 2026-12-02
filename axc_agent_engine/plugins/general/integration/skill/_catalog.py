"""Typed inputs for host-owned skill catalogs. 宿主持有的技能目录输入契约。"""

from collections.abc import Iterable
from typing import Protocol, Required, TypedDict


class SkillDefinition(TypedDict, total=False):
	name: Required[str]
	description: str
	version: str
	when_to_use: str
	trigger_keywords: list[str]
	author: str
	source: str
	trusted: bool
	content: str
	body: str
	content_hash: str
	skill_dir: str
	skill_md: str
	scripts_path: str


class SkillCatalog(Protocol):
	"""Synchronous catalog read at initialization and reload. 初始化和重载时同步读取的目录。"""

	def list_skills(self) -> Iterable[SkillDefinition]: ...
