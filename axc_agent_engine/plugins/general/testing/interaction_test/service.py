"""Bounded interaction evidence independent from the agent. 独立于 Agent 的有界交互证据。"""

import asyncio
import hashlib
import json
from pathlib import Path
from uuid import uuid4

from axc_agent_engine.extensions.errors import StateConflictError

from .contracts import TestEvidence


def check(assertion, observation):
	if assertion.kind == "text_contains":
		return isinstance(assertion.expected, str) and assertion.expected in observation.text
	if assertion.kind == "title_equals":
		return assertion.expected == observation.title
	if assertion.kind == "no_errors":
		return not observation.errors
	value = observation.state
	for name in assertion.path:
		if not isinstance(value, dict) or name not in value:
			raise ValueError(f"Test assertion refers to missing state property: {assertion.path}")
		value = value[name]
	return value == assertion.expected


class InteractionService:
	def __init__(self, driver, root: Path, *, max_sessions: int = 2):
		if max_sessions < 1:
			raise ValueError("max_sessions must be positive")
		self.driver, self.root, self.limit = driver, root.resolve(), max_sessions
		self.root.mkdir(parents=True, exist_ok=True)
		self.sessions, self.timers, self.calls = {}, {}, set()
		self.expired = set()
		self.closed = False

	async def open(self, spec):
		if self.closed:
			raise RuntimeError("Interaction service closed")
		if len(self.sessions) + len(self.calls) >= self.limit:
			raise StateConflictError("Interaction session limit reached")
		call = asyncio.current_task()
		self.calls.add(call)
		identifier = uuid4().hex
		folder = self.root / identifier
		folder.mkdir()
		try:
			self.sessions[identifier] = await self.driver.open(spec, folder)
			self.timers[identifier] = asyncio.create_task(self._expire(identifier, spec.lifetime))
			return identifier
		finally:
			self.calls.discard(call)

	def active(self):
		return tuple(self.sessions)

	async def _expire(self, identifier, lifetime):
		await asyncio.sleep(lifetime)
		self.expired.add(identifier)
		await self.end(identifier)

	def _session(self, identifier):
		if self.closed:
			raise RuntimeError("Interaction service closed")
		if identifier in self.expired:
			raise TimeoutError(f"Interaction session expired: {identifier}")
		return self.sessions[identifier]

	async def inspect(self, session_id, *, state=False):
		session = self._session(session_id)
		async with session.lock:
			return await session.inspect(state)

	async def act(self, session_id, action):
		session = self._session(session_id)
		async with session.lock:
			return await session.act(action)

	async def act_together(self, actions):
		if not actions or len(actions) > self.limit:
			raise ValueError("Invalid simultaneous player count")
		for identifier in actions:
			if identifier not in self.sessions:
				raise KeyError(identifier)
		tasks = {key: asyncio.create_task(self.act(key, value)) for key, value in actions.items()}
		try:
			results = await asyncio.gather(*tasks.values())
		finally:
			for task in tasks.values():
				if not task.done():
					task.cancel()
			await asyncio.gather(*tasks.values(), return_exceptions=True)
		return dict(zip(actions, results, strict=True))

	async def capture(self, session_id):
		session = self._session(session_id)
		async with session.lock:
			return await session.capture()

	async def end(self, session_id):
		if not session_id.isalnum():
			raise ValueError("Invalid session ID")
		closed_file = self.root / session_id / "closed.json"
		if session_id not in self.sessions:
			return json.loads(closed_file.read_text())
		session = self.sessions[session_id]
		timer = self.timers[session_id]
		if timer is not asyncio.current_task():
			timer.cancel()
			await asyncio.gather(timer, return_exceptions=True)
		async with session.lock:
			if session_id not in self.sessions:
				return json.loads(closed_file.read_text())
			result = await session.close()
			closed_file.write_text(json.dumps(result))
			self.sessions.pop(session_id)
			self.timers.pop(session_id)
		return result

	async def test(self, plan):
		identifier = await self.open(plan.session)
		checks, observations, captures = [], [], []
		try:
			for index, step in enumerate(plan.steps):
				if step.action is not None:
					await self.act(identifier, step.action)
				observation = await self.inspect(
					identifier, state=any(item.kind == "state_equals" for item in step.checks)
				)
				observations.append(observation)
				checks.extend(
					{"step": index, "rule": item.model_dump(mode="json"), "passed": check(item, observation)}
					for item in step.checks
				)
				if step.capture:
					captures.append(await self.capture(identifier))
		finally:
			closing = await self.end(identifier)
		if identifier in self.expired:
			raise TimeoutError(f"Interaction test exceeded session lifetime: {identifier}")
		result = TestEvidence(
			id=identifier,
			plan=plan,
			passed=bool(checks) and all(item["passed"] for item in checks),
			checks=tuple(checks),
			observations=tuple(observations),
			captures=tuple(captures),
			video=closing["video"],
		)
		(self.root / identifier / "evidence.json").write_text(result.model_dump_json())
		return result

	def evidence(self, test_id):
		if not test_id.isalnum():
			raise ValueError("Invalid test ID")
		record = TestEvidence.model_validate_json((self.root / test_id / "evidence.json").read_text())
		for capture in record.captures:
			if hashlib.sha256(Path(capture.path).read_bytes()).hexdigest() != capture.sha256:
				raise ValueError("Playtest capture has changed")
		return record

	async def close(self):
		self.closed = True
		calls = tuple(self.calls)
		for call in calls:
			call.cancel()
		results = await asyncio.gather(*calls, return_exceptions=True)
		results += await asyncio.gather(*(self.end(key) for key in tuple(self.sessions)), return_exceptions=True)
		errors = [
			item for item in results if isinstance(item, BaseException) and not isinstance(item, asyncio.CancelledError)
		]
		if errors:
			raise BaseExceptionGroup("Interaction shutdown failed", errors)
