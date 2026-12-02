"""EO corrections use persisted feedback through public host APIs. EO 经公开宿主接口利用持久反馈修正交付。"""

import base64
import hashlib
import json
from pathlib import Path

import pytest

from axc_agent_engine.host import AgentModels, ExecutionPolicy, TaskError, TaskExecutionError
from axc_agent_engine.plugins.runtime.task_runtime.domain.context import TASK_PROMPT_PREFIX
from axc_agent_engine.plugins.runtime.task_runtime.domain.context_encoding import decode_context
from tests.acceptance.test_task_delivery import (
	DeliveryModel,
	candidate,
	compose,
	contract,
	load_agent,
	repository_at,
	requirement,
	tool,
	verify_delivery,
)


def task_context(messages):
	prompt = next(
		item["content"]
		for item in messages
		if item["role"] == "user" and item["content"].startswith(TASK_PROMPT_PREFIX)
	)
	return decode_context(json.loads(prompt[len(TASK_PROMPT_PREFIX) :]))


async def evaluate(request):
	check = await verify_delivery(request)
	actual = Path(request.record.attempts[-1].workspace.root, "src/correction.txt").read_text()
	return check.model_copy(update={"detail": json.dumps({"expected": 7, "actual": int(actual)})})


def correction(messages):
	body = task_context(messages)
	feedback = body["evaluation_feedback"][-1]
	check = feedback["verifications"][0]
	assert not check["passed"]
	assert feedback["result_hash"] == check["result_hash"]
	assert body["contract"]["inputs"] == []
	assert "worker_id" not in feedback and "workspace" not in feedback
	detail = json.loads(check["detail"])
	assert feedback["candidate"]["output"]["value"] == detail["actual"]
	ref = feedback["candidate"]["artifacts"][0]
	payload = next(item["base64"] for item in body["inputs"] if item["reference"] == ref)
	assert f"+{detail['actual']}\n".encode() in base64.b64decode(payload)
	return detail["expected"]


def correction_model():
	return DeliveryModel(
		[
			lambda messages: tool("file_write", {"path": "src/correction.txt", "content": f"{correction(messages)}\n"}),
			lambda messages: candidate(correction(messages)),
		]
	)


async def reject_first(root, workspace, policy=None, verifier=evaluate):
	host, _ = await compose(root, verifier=verifier)
	try:
		model = DeliveryModel([tool("file_write", {"path": "src/correction.txt", "content": "6\n"}), candidate(6)])
		await load_agent(host, root, "correction", model)
		await requirement(host.tasks, "Deliver correction=7; use evaluation evidence to correct a rejected candidate.")
		policy = policy or ExecutionPolicy(max_attempts=2)
		await host.tasks.submit_task(contract("correction", workspace, policy=policy), "eo")
		first = await host.tasks.execute_task("correction")
		assert first.status == "ready"
		assert not first.attempts[0].verifications[0].passed
		return first
	finally:
		await host.close()


async def load_optimizer(host, root, model, strategy):
	path = root / "optimizer.yaml"
	path.write_text(
		f"""name: correction
runtime:
  max_rounds: 10
  allowed_capabilities: [file_write]
plugins:
  builtin_tools:
    enabled: true
    load: [file_write]
  {strategy}:
    enabled: true
"""
		+ ("    mode: auto\n" if strategy == "por" else "")
	)
	await host.load_agent_template(str(path)).instantiate(models=AgentModels(default=model))


@pytest.mark.parametrize("strategy", ["react", "por"])
async def test_eo_corrects_using_durable_feedback_after_host_restart(tmp_path, strategy):
	workspace = repository_at(tmp_path)
	first = await reject_first(tmp_path, workspace)
	host, artifacts = await compose(tmp_path, verifier=evaluate)
	try:
		await load_optimizer(host, tmp_path, correction_model(), strategy)
		second = await host.tasks.wait_task("correction")
		assert second.status == "accepted" and len(second.attempts) == 2
		assert second.attempts[0] == first.attempts[0]
		assert second.attempts[1].manifest.input_artifacts == first.attempts[0].result.artifacts
		for attempt, expected in zip(second.attempts, (6, 7), strict=True):
			assert Path(attempt.workspace.root, "src/correction.txt").read_text() == f"{expected}\n"
			assert f"+{expected}\n".encode() in await artifacts.read(attempt.workspace.patch)
			await host.tasks.release_workspace("correction", attempt_id=attempt.attempt_id)
			assert not Path(attempt.workspace.root).exists()
		assert (await host.tasks.get_task_events("correction"))[-1].status == "accepted"
	finally:
		await host.close()


async def test_eo_stops_at_attempt_budget_without_discarding_rejections(tmp_path):
	workspace = repository_at(tmp_path)
	first = await reject_first(tmp_path, workspace)
	host, _ = await compose(tmp_path, verifier=evaluate)
	try:
		model = DeliveryModel([tool("file_write", {"path": "src/correction.txt", "content": "6\n"}), candidate(6)])
		await load_optimizer(host, tmp_path, model, "react")
		result = await host.tasks.wait_task("correction")
		assert result.status == "failed" and len(result.attempts) == 2
		assert result.attempts[0] == first.attempts[0]
		assert all(not attempt.verifications[0].passed for attempt in result.attempts)
		assert await host.tasks.execute_task("correction") == result
	finally:
		await host.close()


async def test_eo_cancelled_ready_task_does_not_start_correction(tmp_path):
	workspace = repository_at(tmp_path)
	first = await reject_first(tmp_path, workspace)
	host, _ = await compose(tmp_path)
	try:
		await host.tasks.cancel_task("correction", expected_version=first.state_version, reason="stop corrections")
		result = await host.tasks.wait_task("correction")
		assert result.status == "cancelled" and result.attempts == first.attempts
	finally:
		await host.close()


async def test_eo_history_does_not_authorize_resubmitting_old_artifacts(tmp_path):
	workspace = repository_at(tmp_path)
	first = await reject_first(tmp_path, workspace)
	host, _ = await compose(tmp_path)
	try:
		model = DeliveryModel([candidate(7, [first.attempts[0].result.artifacts[0].model_dump(mode="json")])])
		await load_optimizer(host, tmp_path, model, "react")
		with pytest.raises((TaskError, TaskExecutionError), match="outside inherited authority"):
			await host.tasks.execute_task("correction")
		result = await host.tasks.get_task("correction")
		assert result.status == "blocked" and result.attempts[-1].result is None
		assert result.attempts[-1].reconciliation_required
		assert result.attempts[0] == first.attempts[0]
	finally:
		await host.close()


async def test_eo_missing_historical_artifact_fails_before_model_call(tmp_path):
	workspace = repository_at(tmp_path)
	first = await reject_first(tmp_path, workspace)
	ref = first.attempts[0].result.artifacts[0]
	(tmp_path / "artifacts" / hashlib.sha256(ref.scope_id.encode()).hexdigest() / ref.artifact_id).unlink()
	host, _ = await compose(tmp_path)
	try:
		model = DeliveryModel([])
		await load_optimizer(host, tmp_path, model, "react")
		with pytest.raises(TaskError, match="does not exist"):
			await host.tasks.execute_task("correction")
		result = await host.tasks.get_task("correction")
		assert result.status == "failed" and not model.started
		assert result.attempts[-1].manifest is None and result.attempts[-1].workspace is None
	finally:
		await host.close()


async def oversized_evaluation(request):
	check = await evaluate(request)
	return check.model_copy(update={"detail": ";".join(f"Check item {index}" for index in range(10000))})


async def test_eo_feedback_over_budget_is_not_silently_truncated(tmp_path):
	workspace = repository_at(tmp_path)
	await reject_first(
		tmp_path,
		workspace,
		policy=ExecutionPolicy(max_attempts=2, required_input_bytes=12000),
		verifier=oversized_evaluation,
	)
	host, _ = await compose(tmp_path)
	try:
		model = DeliveryModel([])
		await load_optimizer(host, tmp_path, model, "react")
		with pytest.raises(TaskError, match="input budget"):
			await host.tasks.execute_task("correction")
		assert not model.started
		assert (await host.tasks.get_task("correction")).status == "failed"
	finally:
		await host.close()
