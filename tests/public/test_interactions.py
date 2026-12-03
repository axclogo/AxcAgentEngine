"""Typed interaction replies and terminal outcomes. 类型化交互回复及终结结果。"""

import asyncio

import pytest

from axc_agent_engine.host import (
	ApprovalReply,
	ApprovalRequest,
	InteractionMessage,
	InteractionReply,
	InteractionRequestClosedError,
	InteractionTimeoutError,
	InvalidArgumentError,
	QuestionReply,
	QuestionRequest,
	RequestClosed,
	RunClosed,
)
from tests.interaction_fixtures import interaction_channel


@pytest.mark.parametrize("risk", ["safe", "moderate", "dangerous", "blocked"])
async def test_typed_approval_and_question_payloads_preserve_request_identity(risk):
	channel = interaction_channel()
	pending = asyncio.create_task(
		channel.request_interaction("approval_request", {"tool_name": "save", "risk_level": risk}, 1)
	)
	approval: ApprovalRequest = await anext(channel)
	assert approval["risk_level"] == risk
	assert approval["type"] == "approval_request" and approval["tool_name"] == "save"
	channel.reply_to_request(approval["request_id"], reply=ApprovalReply(approved=False, reason="cancel save"))
	answer: InteractionReply = await pending
	assert answer["request_id"] == approval["request_id"] and not answer["approved"]
	pending = asyncio.create_task(channel.request_interaction("question", {"question": "Language?"}, 1))
	question: QuestionRequest = await anext(channel)
	channel.reply_to_request(question["request_id"], reply=QuestionReply(answer="中文"))
	assert (await pending)["answer"] == "中文"
	channel._close_run()
	closed: RunClosed = await anext(channel)
	assert closed == {"type": "run_closed"}
	with pytest.raises(StopAsyncIteration):
		await anext(channel)


async def test_expired_request_has_explicit_error_and_cannot_receive_a_late_reply():
	channel = interaction_channel()
	pending = asyncio.create_task(channel.request_interaction("question", {"question": "Wait?"}, 0.001))
	request: InteractionMessage = await anext(channel)
	with pytest.raises(InteractionTimeoutError, match=request["request_id"]):
		await pending
	closed: RequestClosed = await anext(channel)
	assert closed == {"type": "request_closed", "request_id": request["request_id"], "reason": "timeout"}
	with pytest.raises(InteractionRequestClosedError, match=request["request_id"]):
		channel.reply_to_request(request["request_id"], reply=QuestionReply(answer="late"))
	channel._close_run()
	assert await anext(channel) == {"type": "run_closed"}


@pytest.mark.parametrize(
	"kind,fields,timeout",
	[
		("question", {}, 1),
		("approval_request", {"tool_name": ""}, 1),
		("approval_request", {"tool_name": "save"}, 1),
		("approval_request", {"tool_name": "save", "risk_level": "unknown"}, 1),
		("question", {"question": "q"}, True),
		("question", {"question": "q"}, float("nan")),
		("question", {"question": "q"}, "1"),
		("question", [], 1),
	],
)
async def test_invalid_requests_do_not_publish_or_leave_pending_waiters(kind, fields, timeout):
	channel = interaction_channel()
	with pytest.raises(InvalidArgumentError):
		await channel.request_interaction(kind, fields, timeout)
	channel._close_run()
	assert [message async for message in channel] == [{"type": "run_closed"}]
