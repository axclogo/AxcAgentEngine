"""RedBlueScheduler — 红蓝对抗调度。
RedBlueScheduler — red-blue adversarial scheduling.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
	from axc_agent_engine.sidecar.multi_agent.shared_context import SharedContext


class RedBlueScheduler:
	"""Alternates red and blue speakers, with a judge turn every N rounds.
	红方和蓝方交替发言，每 N 轮裁判发言。"""

	def __init__(self, agents: list, persona: dict[str, dict] | None = None, judge_interval: int = 3) -> None:
		persona = persona or {}
		self._red = []
		self._blue = []
		self._judge = None
		has_team_tag = False
		for agent in agents:
			team = persona.get(agent.name, {}).get("team", "")
			if team == "judge":
				self._judge = agent
				has_team_tag = True
			elif team == "blue":
				self._blue.append(agent)
				has_team_tag = True
			elif team == "red":
				self._red.append(agent)
				has_team_tag = True
		if not has_team_tag:
			# Without team tags, split the list into red first half and blue second half. 没有队伍标记时前半组为红方，后半组为蓝方。
			mid = len(agents) // 2
			self._red = agents[:mid]
			self._blue = agents[mid:]
		if not self._red or not self._blue or judge_interval < 1:
			raise ValueError("Red-blue scheduling requires both red and blue teams and a positive judge interval")
		self._judge_interval = judge_interval

	def steps_per_round(self, agents: list) -> int:
		"""Red plus blue equals two steps per round.
		红 + 蓝 = 2 步 = 1 轮。"""
		return 2

	def select_speakers(self, ctx: SharedContext, agents: list, step: int) -> list:
		# Judge turn. 裁判发言轮次。
		if self._judge and step > 0 and step % self._judge_interval == 0:
			return [self._judge]
		# Alternate red and blue. 红蓝双方轮流发言。
		if step % 2 == 0:
			team = self._red
		else:
			team = self._blue
		idx = (step // 2) % len(team)
		return [team[idx]]
