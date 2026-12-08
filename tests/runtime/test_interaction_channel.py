"""Correlated replies and finite interaction lifetimes. 回复配对与有限交互生命周期。"""

import asyncio

import pytest

from axc_agent_engine.bundles.builtin import HumanInTheLoopPlugin
from axc_agent_engine.extensions.errors import InvalidArgumentError
from axc_agent_engine.extensions.interaction import InteractionChannel, InteractionRequestClosedError
from axc_agent_engine.extensions.run_request import RunOptions
from tests.interaction_fixtures import interaction_channel, no_interaction


async def test_blank_question_answer_is_rejected_without_consuming_the_request():
	channel = InteractionChannel()
	channel._bind_run("blank-answer")
	task = asyncio.create_task(channel.request_interaction("question", {"question": "Continue?"}, 1))
	request = await anext(channel)
	with pytest.raises(InvalidArgumentError, match="nonempty"):
		channel.reply_to_request(request["request_id"], reply={"answer": "   "})
	channel.reply_to_request(request["request_id"], reply={"answer": "yes"})
	assert (await task)["answer"] == "yes"


async def test_two_concurrent_questions_receive_their_own_answers():
	plugin = HumanInTheLoopPlugin()
	plugin.initialize({"approval_timeout": 2}, None)
	channel = interaction_channel()
	tasks = [
		asyncio.create_task(plugin._ask_human({"question": name}, {"interaction_channel": channel}))
		for name in ("a", "b")
	]
	requests = [await anext(channel), await anext(channel)]
	assert requests[0]["request_id"] != requests[1]["request_id"]
	for request in reversed(requests):
		channel.reply_to_request(request["request_id"], reply={"answer": request["question"] + "-answer"})
	assert [item.content["answer"] for item in await asyncio.gather(*tasks)] == ["a-answer", "b-answer"]
	channel._close_run()
	assert [item async for item in channel] == [{"type": "run_closed"}]


@pytest.mark.parametrize("reason", ["run_cancelled", "run_finished"])
async def test_run_close_finishes_every_pending_request_before_final_event(reason):
	channel = interaction_channel()
	tasks = [asyncio.create_task(channel.request_interaction("question", {"question": str(i)}, 10)) for i in range(2)]
	requests = [await anext(channel), await anext(channel)]
	channel._close_run(reason)
	assert [item async for item in channel] == [
		*({"type": "request_closed", "request_id": item["request_id"], "reason": reason} for item in requests),
		{"type": "run_closed"},
	]
	assert all(
		isinstance(item, InteractionRequestClosedError) for item in await asyncio.gather(*tasks, return_exceptions=True)
	)
	for request in requests:
		with pytest.raises(InteractionRequestClosedError):
			channel.reply_to_request(request["request_id"], reply={"answer": "late"})
	channel._close_run(reason)
	with pytest.raises(StopAsyncIteration):
		await anext(channel)
	with pytest.raises(InteractionRequestClosedError):
		await channel.request_interaction("question", {"question": "late"}, 1)


async def test_cancelled_request_is_closed_once_and_cannot_consume_later_replies():
	channel = interaction_channel()
	task = asyncio.create_task(channel.request_interaction("question", {"question": "q"}, 10))
	request = await anext(channel)
	task.cancel()
	with pytest.raises(asyncio.CancelledError):
		await task
	channel._close_run("run_cancelled")
	assert [item async for item in channel] == [
		{"type": "request_closed", "request_id": request["request_id"], "reason": "run_cancelled"},
		{"type": "run_closed"},
	]
	with pytest.raises(InteractionRequestClosedError):
		channel.reply_to_request(request["request_id"], reply={"answer": "late"})


async def test_bad_replies_are_rejected_without_consuming_the_pending_request():
	channel = interaction_channel()
	task = asyncio.create_task(
		channel.request_interaction("approval_request", {"tool_name": "write", "risk_level": "moderate"}, 1)
	)
	request = await anext(channel)
	for payload in [{"approved": "false"}, {"answer": "yes"}, {"approved": True, "extra": 1}]:
		with pytest.raises(InvalidArgumentError):
			channel.reply_to_request(request["request_id"], reply=payload)
	with pytest.raises(InteractionRequestClosedError):
		channel.reply_to_request("missing", reply={"approved": True})
	channel.reply_to_request(request["request_id"], reply={"approved": False, "reason": "no"})
	assert await task == {
		"request_id": request["request_id"],
		"approved": False,
		"reason": "no",
		"decision_source": None,
		"self_check_required": False,
	}
	with pytest.raises(InteractionRequestClosedError):
		channel.reply_to_request(request["request_id"], reply={"approved": True})
	assert await no_interaction(channel)
	channel._close_run()
	assert await anext(channel) == {"type": "run_closed"}


async def test_reply_that_wins_timeout_race_is_not_relabelled_as_timeout(monkeypatch):
	channel = interaction_channel()

	async def expire_after_reply(future, timeout):
		request = await anext(channel)
		channel.reply_to_request(request["request_id"], reply={"answer": "arrived"})
		future.cancel()
		raise TimeoutError

	monkeypatch.setattr(asyncio, "wait_for", expire_after_reply)
	assert (await channel.request_interaction("question", {"question": "q"}, 1))["answer"] == "arrived"
	channel._close_run()
	assert [item async for item in channel] == [{"type": "run_closed"}]


async def test_channel_ownership_and_identity_are_not_reused():
	channel = InteractionChannel()
	with pytest.raises(RuntimeError, match="bound run"):
		await channel.request_interaction("question", {}, 1)
	with pytest.raises(ValueError, match="run_id"):
		channel._bind_run("")
	channel._bind_run("first")
	with pytest.raises(RuntimeError, match="already bound"):
		channel._bind_run("second")
	for kind, fields, timeout in [("other", {}, 1), ("question", {}, 0), ("question", {"request_id": "fake"}, 1)]:
		with pytest.raises(ValueError):
			await channel.request_interaction(kind, fields, timeout)
	with pytest.raises(ValueError):
		channel._close_run("timeout")
	channel._close_run()


async def test_only_one_outbound_consumer_can_wait():
	channel = interaction_channel()
	reader = asyncio.create_task(anext(channel))
	await asyncio.sleep(0)
	with pytest.raises(RuntimeError, match="one outbound consumer"):
		await anext(channel)
	channel._close_run()
	assert await reader == {"type": "run_closed"}


@pytest.mark.parametrize(
	"options", [{"approval_queue": object()}, {"response_queue": object()}, {"interaction_channel": object()}]
)
def test_old_run_options_and_untyped_channels_are_rejected(options):
	with pytest.raises(InvalidArgumentError if "interaction_channel" in options else TypeError):
		RunOptions(**options)
	assert not hasattr(RunOptions, "from_dict")


async def test_parallel_step_contexts_share_channel_without_copying_pending_state():
	from axc_agent_engine.extensions.execution import ExecutionContext
	from axc_agent_engine.extensions.tool_context import ToolContext

	parent = ExecutionContext()
	parent.runtime.interaction_channel = interaction_channel()
	children = [parent.fork_for_child({"por_step_id": str(i)}) for i in range(2)]
	plugin = HumanInTheLoopPlugin()
	plugin.initialize({"ask_human_timeout": 1}, None)
	tasks = [
		asyncio.create_task(
			plugin._ask_human(
				{"question": child.state.metadata["por_step_id"]},
				ToolContext(interaction_channel=child.runtime.interaction_channel).to_dict(),
			)
		)
		for child in children
	]
	channel = parent.runtime.interaction_channel
	requests = [await anext(channel), await anext(channel)]
	for request in reversed(requests):
		channel.reply_to_request(request["request_id"], reply={"answer": request["question"]})
	assert [result.content["answer"] for result in await asyncio.gather(*tasks)] == ["0", "1"]
	channel._close_run()
	assert await anext(channel) == {"type": "run_closed"}


async def test_consumer_can_start_before_run_but_cannot_move_to_another_event_loop():
	channel = InteractionChannel()
	reader = asyncio.create_task(anext(channel))
	await asyncio.sleep(0)
	with pytest.raises(RuntimeError, match="bound run"):
		await channel.request_interaction("question", {"question": "too early"}, 1)
	channel._bind_run("run")

	def wrong_loop():
		return asyncio.run(anext(channel))

	with pytest.raises(RuntimeError, match="cross event loops"):
		await asyncio.to_thread(wrong_loop)
	channel._close_run()
	assert await reader == {"type": "run_closed"}
