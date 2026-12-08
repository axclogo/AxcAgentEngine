"""Public task tool declaration. 公开任务工具声明。"""

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.plugins.runtime.task_runtime.models import ReconciliationProposal

RECONCILIATION_DECLARATION = ToolDeclaration(
	"reconcile_task",
	"核对任务写入",
	"Reconcile task writes",
	"task_reconcile",
	"moderate",
	description="Reconcile a blocked descendant after successful read-only tools verify the actual external "
	"state. Supply current-attempt evidence collected after blocking and classify every unknown write. "
	"safe_to_retry requires all effects not_applied and remaining attempts; stop_with_known_effects "
	"stops the task without replay, preserving applied or partial effects. Descendants must be settled first. "
	"Never guess, reconcile yourself, ancestors or siblings. Only an engine-created root reconciliation "
	"run may reconcile its own root. Host approval policy applies. Returns authoritative state and evidence.",
	parameters=ReconciliationProposal.model_json_schema(),
	invocation="agent",
	availability=None,
)
