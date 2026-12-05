"""Extract goal/steps plans from content, not tool calls. 从响应正文提取目标和步骤计划，不解析工具调用。"""

from dataclasses import replace
from typing import Any

from axc_agent_engine.extensions.errors import SchemaError
from axc_agent_engine.plugins.general.reasoning.por.planning.planner import Plan, create_plan, validate_plan
from axc_agent_engine.utils.json_utils import extract_json_object


class PlanningService:
	"""Create and extract execution plans. 为 POR 路由创建并提取执行计划。"""

	@staticmethod
	async def generate_plan(llm_caller: Any, ctx: Any, goal: str) -> Plan:
		"""Request a plan through normalized model responses. 通过标准化模型响应生成计划，专有格式留在供应方内部。"""
		prompt = (
			"请为用户任务创建一个简洁的执行计划。只返回 JSON，结构如下：\n"
			'{"goal":"...","steps":[{"step_id":1,"description":"...","depends_on":[],"tools_needed":[]}]}\n'
			"不要调用工具。用户任务：\n"
			f"{goal}"
		)
		messages = [
			{"role": "system", "content": "你是运行时 POR 路由的规划服务，只负责生成结构化执行计划。"},
			{"role": "user", "content": prompt},
		]
		plan_ctx = replace(ctx, config=replace(ctx.config, stream=False))
		message, _events = await llm_caller.call(plan_ctx, messages, None)
		plan = PlanningService.detect_plan(message)
		if plan and plan.steps:
			return plan
		raise SchemaError("Planning must return a valid nonempty plan")

	@staticmethod
	def detect_plan(message: dict[str, Any]) -> Plan | None:
		"""Extract a goal/steps JSON plan, or return None. 提取包含目标与步骤的 JSON 计划，未找到返回 None。"""
		content = message.get("content", "") or ""
		if not content or "goal" not in content or "steps" not in content:
			return None
		data = extract_json_object(content)
		goal = data.get("goal", "")
		steps = data.get("steps", [])
		if goal and isinstance(steps, list) and steps:
			plan = create_plan(goal, steps)
			validate_plan(plan)
			return plan
		return None
