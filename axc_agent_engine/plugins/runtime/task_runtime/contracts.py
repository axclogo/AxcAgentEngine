"""Public task capabilities, independent of their implementation. 独立于实现的公开任务能力。"""

from typing import Protocol

from axc_agent_engine.extensions.schema import ToolDefinition
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.runtime.task_runtime.models import (
	ArtifactRef,
	EffectResolution,
	RequirementCheck,
	RequirementRevision,
	TaskContract,
	TaskEvent,
	TaskPage,
	TaskQuery,
	TaskRecord,
	TaskSubmission,
	WorkspaceRecord,
)
from axc_agent_engine.plugins.runtime.task_runtime.proposals import (
	ArtifactPublication,
	Delegation,
	DelegationBatch,
	TaskCancellation,
	TaskSelector,
	TaskWait,
)


class Requirements(Protocol):
	"""Revisioned requirements; getters never return None. 版本化需求；读取接口不返回 None。"""

	async def create(self, requirement: RequirementRevision) -> RequirementRevision:
		"""Persist revision 1; invalid input or duplicate revision raises a typed TaskError. 保存首版；非法或重复版本抛任务异常。"""
		...

	async def revise(self, requirement: RequirementRevision, *, expected_revision: int) -> RequirementRevision:
		"""Persist next revision and invalidate affected tasks; conflicts raise TaskConflictError. 保存新版并使旧任务失效；冲突抛异常。"""
		...

	async def get_latest(self, requirement_id: str) -> RequirementRevision:
		"""Read latest revision; TaskNotFoundError includes the missing ID. 只读最新版本；缺失抛含 ID 的异常。"""
		...

	async def get_revision(self, requirement_id: str, *, revision: int) -> RequirementRevision:
		"""Read an exact revision; invalid revision or missing data raises typed TaskError. 只读指定版本；非法或缺失抛任务异常。"""
		...


class DelegationPort(Protocol):
	"""Authority-scoped operations for model-facing consumers. 面向模型消费者的限定权限操作。"""

	def allows(self, agent_name: str) -> bool: ...
	def parameter_schema(self, schema: dict) -> dict: ...
	def output(self, record: TaskRecord) -> ToolOutput: ...
	def reconciliation_tool(self) -> ToolDefinition: ...
	def validate_publication(self) -> None: ...
	async def proposal(self, proposal: Delegation) -> TaskSubmission: ...
	async def authorize(self, task_id: str) -> TaskRecord: ...
	async def validate_delegation(self, proposal: Delegation) -> None: ...
	async def validate_selector(self, request: TaskSelector) -> None: ...
	async def validate_batch(self, batch: DelegationBatch) -> None: ...
	async def delegate(self, proposal: Delegation) -> TaskRecord: ...
	async def delegate_batch(self, batch: DelegationBatch) -> list[TaskRecord]: ...
	async def wait(self, request: TaskWait) -> TaskRecord: ...
	async def cancel(self, request: TaskCancellation) -> TaskRecord: ...
	async def publish(self, request: ArtifactPublication) -> ArtifactRef: ...


class TaskRuntime(Protocol):
	"""Public task workflow; host owns the runtime lifetime. 公开任务流程；生命周期由宿主拥有。"""

	@property
	def requirements(self) -> Requirements: ...

	async def submit_task(self, contract: TaskContract, idempotency_key: str) -> TaskRecord:
		"""Persist a validated contract; invalid, missing or conflicting inputs raise TaskError. 校验并持久提交；非法、缺失或冲突抛异常。"""
		...

	async def submit_tasks(self, submissions: tuple[TaskSubmission, ...]) -> list[TaskRecord]:
		"""Atomically submit a task graph; any invalid submission aborts the batch. 原子提交任务图；任一非法提交使整批失败。"""
		...

	async def execute_task(self, task_id: str) -> TaskRecord:
		"""Execute and independently verify; missing tasks or execution failures raise. 执行并独立验收；任务缺失或执行错误抛异常。"""
		...

	async def execute_tasks(self, task_ids: tuple[str, ...]) -> list[TaskRecord]:
		"""Execute concurrently; failures propagate and successful effects remain recorded. 并发执行；错误传播，已发生效果保留记录。"""
		...

	async def wait_task(self, task_id: str, *, timeout_seconds: float | None = None) -> TaskRecord:
		"""Drive eligible work; None waits indefinitely, deadline raises TaskWaitTimeoutError. 驱动可执行任务；None 无限等待，到期抛超时。"""
		...

	async def list_tasks(self, query: TaskQuery | None = None) -> TaskPage: ...

	async def get_task(self, task_id: str) -> TaskRecord:
		"""Read one record; TaskNotFoundError on missing ID. 只读记录；不存在抛 TaskNotFoundError。"""
		...

	async def find_task(self, task_id: str) -> TaskRecord | None:
		"""Read one record or None when absent; no writes. 只读记录，不存在返回 None，无副作用。"""
		...

	async def get_task_events(self, task_id: str, *, after_sequence: int = 0) -> list[TaskEvent]:
		"""Read durable transitions after sequence; missing task or invalid cursor raises. 只读指定序号后的事件；任务缺失或游标非法抛异常。"""
		...

	async def check_requirements(self, task_id: str) -> RequirementCheck:
		"""Read pinned/latest versions including dependencies; missing task raises. 只读任务及依赖的引用版与最新版；缺失抛异常。"""
		...

	async def cancel_task(self, task_id: str, *, expected_version: int | None, reason: str) -> TaskRecord:
		"""None requests current-state cancellation; integers require that version. None 原子请求停止当前任务；整数严格校验版本。"""
		...

	async def reconcile_effects(
		self, task_id: str, *, expected_version: int, resolution: EffectResolution
	) -> TaskRecord:
		"""Persist host-verified effects; invalid state/version/conclusion raises. 保存宿主核实结论；状态、版本或结论不合法抛异常。"""
		...

	async def recover_tasks(self) -> list[TaskRecord]:
		"""Recover expired leases and run read-only reconciliation; resource failures propagate. 回收过期租约并只读核对；资源错误传播。"""
		...

	async def run_workers(self, *, poll_interval_seconds: float = 0.1) -> None:
		"""Run durable queue until cancelled/closed; invalid interval or worker failure raises. 持续处理持久队列；非法间隔或执行错误抛异常。"""
		...

	async def release_workspace(self, task_id: str, *, attempt_id: str) -> WorkspaceRecord:
		"""Remove a settled worktree, retaining artifacts; active/unknown/missing attempts raise. 删除已核实工作区并保留产物；活动或缺失抛异常。"""
		...


class TaskPluginPort(TaskRuntime, Protocol):
	"""Plugin-only delegation authority; not part of the host facade. 插件专用委派权限，不属于宿主门面。"""

	def delegation_access(self, allowed: frozenset[str], denied: frozenset[str]) -> DelegationPort: ...


TASKS: ServiceKey[TaskPluginPort] = ServiceKey("tasks.runtime")
