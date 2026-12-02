"""Typed final-output rejection for hosts. 面向宿主的最终输出拒绝异常。"""

from typing import Any

from axc_agent_engine.extensions.errors import ErrorCategory, ErrorEnvelope, PluginError


class OutputContractError(PluginError):
	"""Raised when strict output contract validation fails. 严格输出契约校验失败。"""

	def __init__(self, errors: list[str], details: dict[str, Any] | None = None) -> None:
		self.errors = list(errors)
		self.envelope = ErrorEnvelope(
			code="output.contract_violation",
			message="Final output failed output format contract validation",
			category=ErrorCategory.CONTRACT,
			retryable=False,
			details=details or {"errors": self.errors},
		)
		super().__init__(self.envelope.message + ": " + "; ".join(self.errors))
