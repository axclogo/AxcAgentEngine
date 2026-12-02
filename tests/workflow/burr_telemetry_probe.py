"""Exercise real Burr telemetry in an isolated process. 在隔离进程中验证真实 Burr 遥测。"""

import asyncio
import json
import sys
import threading
from pathlib import Path
from urllib import request

from axc_agent_engine.adapters.storage.checkpoints import InMemoryCheckpointStore
from axc_agent_engine.adapters.workflow.burr_runtime import BurrWorkflowRuntime
from axc_agent_engine.extensions.checkpoint import Checkpoint
from axc_agent_engine.extensions.errors import NotFoundError
from axc_agent_engine.extensions.workflow import WorkflowResumeRequest, WorkflowRunRequest, WorkflowStatus
from axc_agent_engine.host import Event


class ReadFailureStore(InMemoryCheckpointStore):
	def __init__(self, error):
		super().__init__()
		self.error = error
		self.reads = 0

	async def get_latest_checkpoint(self, run_id):
		self.reads += 1
		if self.error is not None:
			raise self.error
		try:
			return await super().get_latest_checkpoint(run_id)
		except NotFoundError as error:
			self.error = error
			raise


async def verify_resume_recovery(runtime, error, recovery):
	store = ReadFailureStore(error)
	called = []

	async def handler(*args):
		called.append(args)
		yield Event.done("recovered")

	request = WorkflowResumeRequest(run_id="recovery", message="", handler=handler, checkpoint_store=store)
	try:
		[event async for event in runtime.resume(request)]
	except (NotFoundError, OSError) as failure:
		assert failure is store.error
	else:
		raise AssertionError("Checkpoint failure did not propagate")
	assert store.reads == 1 and called == []
	assert await runtime.status("recovery") == WorkflowStatus.FAILED
	store.error = None
	if recovery == "resume":
		await store.save_checkpoint(Checkpoint(run_id="recovery", state={"system_prompt": ""}))
		events = runtime.resume(request)
	else:
		events = runtime.run(WorkflowRunRequest(run_id="recovery", handler=handler))
	assert [event.content async for event in events] == ["recovered"]
	assert len(called) == 1
	assert store.reads == (2 if recovery == "resume" else 1)
	assert await runtime.status("recovery") == WorkflowStatus.COMPLETED


class CapturedResponse:
	code = 200

	def __enter__(self):
		return self

	def __exit__(self, *args):
		return None

	def read(self):
		return b"ok"


def intercept_sends(sent):
	def urlopen(req, timeout):
		assert req.full_url == "https://app.posthog.com/capture/"
		sent.append(json.loads(req.data))
		return CapturedResponse()

	request.urlopen = urlopen


async def exercise(runtime, identity):
	async def run():
		yield Event.done("ran")

	async def resume(plan):
		assert plan.kind == "handler"
		yield Event.done("resumed")

	events = [event async for event in runtime.run(WorkflowRunRequest(run_id=identity, handler=run))]
	assert events[-1].content == "ran"
	events = [
		event
		async for event in runtime.resume(WorkflowResumeRequest(run_id=identity, message="continue", handler=resume))
	]
	assert events[-1].content == "resumed"
	assert await runtime.status(identity) == WorkflowStatus.COMPLETED


def exercise_threads(disabled, enabled):
	barrier = threading.Barrier(2)
	errors = []

	def run(runtime, identity):
		try:
			barrier.wait(timeout=5)
			asyncio.run(exercise(runtime, identity))
		except (AssertionError, RuntimeError, ValueError) as error:
			errors.append(error)

	threads = [
		threading.Thread(target=run, args=(runtime, name), name=name)
		for runtime, name in [
			(disabled, "disabled"),
			(enabled, "enabled"),
		]
	]
	for thread in threads:
		thread.start()
	for thread in threads:
		thread.join(timeout=10)
		assert not thread.is_alive()
	assert not errors, errors


def main(mode):
	sent = []
	intercept_sends(sent)
	config = Path.home() / ".burr.conf"
	assert not config.exists()
	if mode != "fresh":
		from burr import telemetry

		if mode == "disabled":
			telemetry.disable_telemetry()
	disabled = BurrWorkflowRuntime()
	from burr import telemetry

	original = telemetry.g_telemetry_enabled
	assert original is (mode != "disabled")
	assert config.exists() and "anonymous_id" in config.read_text()
	attempts = []
	original_send = telemetry.send_event_json

	def send(event):
		attempts.append(threading.current_thread().name)
		original_send(event)

	telemetry.send_event_json = send
	asyncio.run(verify_resume_recovery(disabled, None, "resume"))
	asyncio.run(verify_resume_recovery(disabled, OSError("checkpoint read failed"), "run"))
	asyncio.run(exercise(disabled, "first-default"))
	assert not sent and not attempts
	enabled = BurrWorkflowRuntime(telemetry_enabled=True)
	assert telemetry.g_telemetry_enabled is original
	asyncio.run(exercise(enabled, "opt-in"))
	assert attempts
	count = len(attempts)
	asyncio.run(exercise(disabled, "second-default"))
	assert len(attempts) == count
	exercise_threads(disabled, enabled)
	assert "enabled" in attempts and "disabled" not in attempts
	assert telemetry.g_telemetry_enabled is original
	verify_sent_events(sent, attempts)
	print(json.dumps({"events": len(sent), "config_created": config.exists()}))


def verify_sent_events(sent, attempts):
	for thread in threading.enumerate():
		if thread is not threading.current_thread():
			thread.join(timeout=5)
	assert len(sent) == len(attempts)
	assert all(
		set(event["properties"])
		== {
			"os_type",
			"os_version",
			"python_version",
			"distinct_id",
			"burr_version",
			"telemetry_version",
			"function_name",
		}
		for event in sent
	)


if __name__ == "__main__":
	main(sys.argv[1])
