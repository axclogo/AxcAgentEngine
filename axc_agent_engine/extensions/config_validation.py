"""Configuration diagnostics without runtime resources. 不依赖运行资源的配置诊断。"""

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentConfigIssue:
	path: tuple[str | int, ...]
	code: str
	message: str
