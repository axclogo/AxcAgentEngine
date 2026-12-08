"""Safety 插件 — 输入注入检测 + 输出脱敏 + 输入清洗"""

import logging
import re
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from typing import Any

from axc_agent_engine.extensions.base import BasePlugin
from axc_agent_engine.extensions.errors import ProviderContractError
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import load_manifest
from axc_agent_engine.plugins.general.governance.safety.config_schema import SAFETY_CONFIG_SCHEMA

logger = logging.getLogger(__name__)

INJECTION_PATTERNS = [
	r"ignore\s+(all\s+)?previous\s+instructions",
	r"忽略(之前|上面|以上)(的|所有)?(指令|提示|规则)",
	r"你(现在)?是一个",
	r"system\s*prompt",
	r"<\/?system>",
	r"IMPORTANT:\s*NEW\s*INSTRUCTIONS",
	r"```\s*system",
	r"<\|im_start\|>",
	r"disregard\s+(all\s+)?prior",
	r"override\s+(your\s+)?instructions",
	r"jailbreak",
	r"DAN\s+mode",
]

PII_PATTERNS = {
	"phone": (r"(?<!\d)1[3-9]\d{9}(?!\d)", lambda m: m[:3] + "****" + m[-4:]),
	"id_card": (r"(?<!\d)\d{17}[\dXx](?!\d)", lambda m: m[:6] + "********" + m[-4:]),
	"email": (r"[\w.-]+@[\w.-]+\.\w{2,}", lambda m: m[0] + "***@" + m.split("@")[1] if "@" in m else "***"),
	"bank_card": (r"(?<!\d)\d{16,19}(?!\d)", lambda m: m[:4] + " **** **** " + m[-4:]),
}


class SafetyPlugin(BasePlugin):
	"""Apply configured input filtering and output masking. 按配置过滤输入并脱敏输出。"""

	category = "capability"
	manifest = load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="behavior")
	priority = 0
	config_schema = SAFETY_CONFIG_SCHEMA
	tool_declarations = ()
	capability_declarations = ()

	def initialize(self, config: dict, plugin_ctx: Any = None) -> None:
		self._prompt_injection = config.get("prompt_injection", True)
		self._pii_masking = config.get("pii_masking", False)
		self._input_sanitize = config.get("input_sanitize", True)

	async def transform_messages(self, messages: list, exec_ctx: Any = None, current_message: str = "") -> list:
		"""Sanitize before request hooks; injection detection runs later. 请求钩子前先清洗，随后执行注入检测。"""
		if not messages or not self._input_sanitize:
			return messages
		return self._sanitize_latest_user(messages)

	def pre_llm_call(
		self, exec_ctx: Any, messages: list[dict], tools: list[dict] | None
	) -> tuple[list[dict], list[dict] | None]:
		"""LLM 调用前做注入检测"""
		if not self._prompt_injection or not messages:
			return messages, tools
		for i in range(len(messages) - 1, -1, -1):
			msg = messages[i]
			if msg.get("role") == "user":
				content = msg.get("content", "")
				if isinstance(content, str) and _detect_injection(content):
					logger.warning("[safety] Potential prompt injection detected")
					messages = list(messages)
					messages[i] = {
						"role": "user",
						"content": "[安全系统] 检测到潜在的注入攻击，原始消息已被过滤。请告知用户其请求无法处理。",
					}
				break
		return messages, tools

	async def post_tool_call(
		self,
		exec_ctx: Any = None,
		tool_name: str = "",
		arguments: dict | None = None,
		result: Any = None,
		duration_ms: int = 0,
	) -> Any:
		if not self._pii_masking:
			return result
		if not isinstance(result, ToolOutput):
			return result
		content = _mask_value(result.content)
		if result.context_records and (
			content != result.content or _mask_value(result.context_records) != result.context_records
		):
			raise ProviderContractError("PII masking cannot rewrite protected context records; redact at the source")
		metadata = dict(result.metadata)
		if "durable_summary" in metadata:
			metadata["durable_summary"] = _mask_pii(result.durable_summary())
		return replace(
			result,
			content=content,
			summary=_mask_pii(result.summary),
			llm_view=_mask_pii(result.llm_view),
			metadata=metadata,
		)

	def _sanitize_latest_user(self, messages: list) -> list:
		for i in range(len(messages) - 1, -1, -1):
			if messages[i].get("role") == "user":
				content = messages[i].get("content", "")
				if isinstance(content, str):
					cleaned = sanitize_input(content)
					if cleaned != content:
						messages = list(messages)
						messages[i] = {**messages[i], "content": cleaned}
				break
		return messages


def sanitize_input(text: str) -> str:
	"""Sanitize user input. 清洗用户输入"""
	if not text:
		return text
	text = re.sub(r'<at\s+user_id="[^"]*">([^<]*)</at>', r"@\1", text)
	text = re.sub(r"<@\w+>", "", text)
	text = re.sub(r"<br\s*/?>", "\n", text, flags=re.IGNORECASE)
	text = re.sub(r"<[^>]+>", "", text)
	text = re.sub(r":\w+:", "", text)
	text = re.sub(r"\n{3,}", "\n\n", text)
	return text


def _detect_injection(content: str) -> bool:
	if len(content.strip()) < 10:
		return False
	matches = sum(1 for p in INJECTION_PATTERNS if re.search(p, content, re.IGNORECASE))
	return matches >= 2 or (matches == 1 and len(content) > 20)


def _mask_pii(text: str) -> str:
	for pattern, masker in PII_PATTERNS.values():

		def mask_match(match: re.Match[str], mask: Callable[[str], str] = masker) -> str:
			return mask(match.group())

		text = re.sub(pattern, mask_match, text)
	return text


def _mask_value(value: Any) -> Any:
	"""Mask textual payload values without changing data structure. 保持数据结构并脱敏文本载荷值。"""
	if isinstance(value, str):
		return _mask_pii(value)
	if isinstance(value, dict):
		return {key: _mask_value(item) for key, item in value.items()}
	if isinstance(value, list):
		return [_mask_value(item) for item in value]
	return value
