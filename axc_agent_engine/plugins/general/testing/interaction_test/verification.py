"""Rerun contract-owned checks against a host-attested source. 对宿主核实的源码重新执行契约检查。"""

import json

from axc_agent_engine.plugins.runtime.task_runtime.models import VerificationRecord
from axc_agent_engine.plugins.runtime.task_runtime.verification import result_hash

from .contracts import TestPlan

INTERACTION_RULE_SCHEMA = TestPlan.model_json_schema()


def interaction_verifier(interaction, current_source_digest):
	"""The host attests what its preview actually serves. 宿主证明预览实际提供的源码版本。"""

	async def verify(request):
		plan = TestPlan.model_validate(request.check.rule)
		result = request.record.attempts[-1].result
		checks = {
			"source_before": current_source_digest() == plan.source_digest,
			"candidate": result.output == {"source_digest": plan.source_digest},
		}
		evidence = None
		if all(checks.values()):
			evidence = await interaction.test(plan)
			checks["source_after"] = current_source_digest() == plan.source_digest
			checks["interaction"] = evidence.passed
		return VerificationRecord(
			check_id=request.check.check_id,
			verifier_id=request.check.verifier_id,
			contract_hash=request.record.contract.digest,
			result_hash=result_hash(result),
			passed=all(checks.values()),
			detail=json.dumps(
				{
					"checks": checks,
					"failed_checks": [key for key, passed in checks.items() if not passed],
					"evidence": evidence.model_dump(mode="json") if evidence else None,
				},
				ensure_ascii=False,
			),
		)

	return verify
