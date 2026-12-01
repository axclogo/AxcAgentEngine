"""Trusted approval state owned by the invocation. 调用持有的可信审批状态。"""

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class ToolApproval:
	status: Literal["approved", "not_required"] = "not_required"
	request_id: str | None = None

	def __post_init__(self) -> None:
		if self.status not in {"approved", "not_required"}:
			raise ValueError("Unknown tool approval status")
		if self.status == "approved" and (not isinstance(self.request_id, str) or not self.request_id.strip()):
			raise ValueError("Approved tools require a request identity")
		if self.status == "not_required" and self.request_id is not None:
			raise ValueError("Unrequested approval cannot carry a request identity")
