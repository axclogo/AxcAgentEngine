"""Resolve HTTP agent names against the host engine. 通过宿主引擎解析 HTTP Agent 名称。"""

import asyncio
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
	from axc_agent_engine.extensions.agent_ports import Agent, Host
	from axc_agent_engine.extensions.models import AgentModels


@dataclass
class HostState:
	host: "Host"
	models: "AgentModels"
	agents_dir: str | None = None
	_load_lock: asyncio.Lock = field(default_factory=asyncio.Lock, init=False)

	async def find_agent(self, agent_name: str) -> "Agent | None":
		"""Resolve or load a template once, returning None for unknown names. 查找或加载一次模板，不存在时返回 None。"""
		async with self._load_lock:
			agent = self.host.find_agent(agent_name)
			if agent is not None:
				return agent
			for path in self._templates():
				if path.stem == agent_name:
					template = self.host.load_agent_template(str(path))
					loaded = self.host.find_agent(template.config.name)
					return loaded if loaded is not None else await template.instantiate(models=self.models)
			return None

	def list_agents(self) -> list[dict[str, str]]:
		agents = {agent.registered_name: agent.description for agent in self.host.list_agents()}
		for path in self._templates():
			agents.setdefault(path.stem, "")
		return [{"name": name, "description": description} for name, description in agents.items()]

	def _templates(self) -> Iterator[Path]:
		if not self.agents_dir:
			return
		root = Path(self.agents_dir).resolve()
		if root.is_dir():
			for path in sorted(root.iterdir()):
				if path.suffix in {".yaml", ".yml"} and path.is_file() and path.resolve().is_relative_to(root):
					yield path
