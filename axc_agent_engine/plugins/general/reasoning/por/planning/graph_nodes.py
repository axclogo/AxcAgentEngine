"""pydantic-graph POR nodes.

The node functions delegate behavior to a service while graph edges own state
transitions and loop control.
由 pydantic-graph 驱动的 POR 节点。"""

from __future__ import annotations

from collections.abc import Awaitable
from sys import exception
from typing import TYPE_CHECKING, TypeVar, cast

from pydantic_graph import StepContext

if TYPE_CHECKING:
	from axc_agent_engine.plugins.general.reasoning.por.planning.por_runner import PORExecutionService

from axc_agent_engine.plugins.general.reasoning.por.planning.graph_state import PORGraphResult, PORGraphState

Result = TypeVar("Result")


async def _run_node(ctx: StepContext, operation: Awaitable[Result]) -> Result:
	try:
		return await operation
	finally:
		# The graph's cancelled result channel drops node failures. 图取消后的结果通道会丢失节点异常。
		if isinstance(error := exception(), Exception):
			cast(PORGraphState, ctx.state).node_error = error


async def announce_plan(ctx: StepContext) -> None:
	await _run_node(ctx, cast("PORExecutionService", ctx.deps).announce_plan(ctx.state))


async def select_steps(ctx: StepContext) -> None:
	await _run_node(ctx, cast("PORExecutionService", ctx.deps).select_steps(ctx.state))


async def execute_step(ctx: StepContext) -> None:
	await _run_node(ctx, cast("PORExecutionService", ctx.deps).execute_step(ctx.state))


async def observe_step(ctx: StepContext) -> None:
	await _run_node(ctx, cast("PORExecutionService", ctx.deps).observe_step(ctx.state))


async def replan_step(ctx: StepContext) -> PORGraphState:
	await _run_node(ctx, cast("PORExecutionService", ctx.deps).replan_step(ctx.state))
	return ctx.state


async def finalize_plan(ctx: StepContext) -> PORGraphResult:
	return await _run_node(ctx, cast("PORExecutionService", ctx.deps).finalize_plan(ctx.state))
