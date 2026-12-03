"""Typed run inputs and normalized internal requests. 有类型的运行输入与内部规范化请求。"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from uuid import uuid4

from axc_agent_engine.extensions.errors import InvalidArgumentError
from axc_agent_engine.extensions.interaction import InteractionChannel
from axc_agent_engine.extensions.schema import LLMMessage


class SendMessageStatus(str, Enum):
	ACCEPTED = "accepted"
	PROCESSED = "processed"
	UNPROCESSED = "unprocessed"


@dataclass(frozen=True)
class RunCancellation:
	run_id: str
	reason: str
	already_cancelled: bool


@dataclass(frozen=True)
class RunOptions:
	"""Per-run controls and model arguments. 单次运行的控制参数与模型参数。"""

	run_id: str | None = None
	stream_idle_timeout: int | None = None
	interaction_channel: InteractionChannel | None = None
	stream: bool | None = None
	model_options: dict[str, Any] = field(default_factory=dict)
	metadata: dict[str, Any] = field(default_factory=dict)

	def __post_init__(self) -> None:
		if self.run_id is not None:
			require_identifier(self.run_id, "run_id")
		if self.stream is not None and type(self.stream) is not bool:
			raise InvalidArgumentError("RunOptions.stream must be a boolean or None")
		if self.stream_idle_timeout is not None and (
			type(self.stream_idle_timeout) is not int or self.stream_idle_timeout <= 0
		):
			raise InvalidArgumentError("RunOptions.stream_idle_timeout must be a positive integer or None")
		if self.interaction_channel is not None and not isinstance(self.interaction_channel, InteractionChannel):
			raise InvalidArgumentError("RunOptions.interaction_channel must be an InteractionChannel")
		if not isinstance(self.model_options, dict) or not isinstance(self.metadata, dict):
			raise InvalidArgumentError("RunOptions.model_options and metadata must be dictionaries")
		if "run_id" in self.metadata:
			raise InvalidArgumentError("Set RunOptions.run_id instead of metadata.run_id")


def require_identifier(value: str, name: str) -> None:
	"""Validate an opaque identifier without rewriting it. 校验不透明标识，不改写输入。"""
	require_text(value, name)


def require_text(value: str, name: str) -> None:
	"""Require nonblank text while preserving whitespace and Unicode. 要求非空白文本，保留空格及 Unicode。"""
	if not isinstance(value, str) or not value.strip():
		raise InvalidArgumentError(f"{name} must be a nonempty string: {value!r}")


@dataclass(frozen=True)
class RunRequest:
	user_message: str
	session_id: str = ""
	stream: bool = True
	messages: list[dict[str, Any]] | None = None
	llm_options: dict[str, Any] = field(default_factory=dict)
	options: RunOptions = field(default_factory=RunOptions)
	metadata: dict[str, Any] = field(default_factory=dict)

	@classmethod
	def create(
		cls,
		input: str | list[LLMMessage],
		*,
		session_id: str | None = None,
		stream: bool = True,
		options: RunOptions | None = None,
	) -> RunRequest:
		options = RunOptions() if options is None else options
		if not isinstance(options, RunOptions):
			raise InvalidArgumentError("options must be RunOptions or None")
		if session_id is not None:
			require_identifier(session_id, "session_id")
		messages = None
		if isinstance(input, list) and input and all(isinstance(message, LLMMessage) for message in input):
			messages = [message.to_dict() for message in input]
			from axc_agent_engine.plugin_support.messages import extract_last_user_message

			user_message = extract_last_user_message(messages)
		elif isinstance(input, str):
			user_message = input
		else:
			raise InvalidArgumentError("input must be a string or a nonempty list of LLMMessage")
		return cls(
			user_message=user_message,
			session_id=session_id or "",
			stream=options.stream if options.stream is not None else stream,
			messages=deepcopy(messages),
			llm_options=deepcopy(options.model_options),
			options=options,
			metadata={**deepcopy(options.metadata), "run_id": options.run_id or uuid4().hex[:16]},
		)
