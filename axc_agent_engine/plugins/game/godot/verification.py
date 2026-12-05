"""Independent native tests against contract-pinned source. 对契约固定源码执行独立原生测试。"""

import json
from pathlib import Path
from typing import Any

from axc_agent_engine.plugins.runtime.task_runtime.models import VerificationRecord
from axc_agent_engine.plugins.runtime.task_runtime.verification import result_hash

from .contracts import GodotTest
from .service import source_hashes

GODOT_RULE_SCHEMA: dict[str, Any] = {
	"type": "object",
	"properties": {
		"project_id": {"type": "string", "minLength": 1},
		"revision": {"type": "integer", "minimum": 1},
		"test": GodotTest.model_json_schema(),
	},
	"required": ["project_id", "revision", "test"],
	"additionalProperties": False,
}
GODOT_RULE_SCHEMA["$defs"] = GODOT_RULE_SCHEMA["properties"]["test"].pop("$defs")


def godot_verifier(godot, projects):
	"""Services must be borrowed from a retained host scope. 服务必须借自宿主持有的作用域。"""

	async def verify(request):
		rule = request.check.rule
		revision = projects.read(rule["project_id"], rule["revision"])
		plan = GodotTest.model_validate(rule["test"])
		expected = {item.path: item.sha256 for item in revision.files}
		result = request.record.attempts[-1].result
		checks = {
			"candidate": result.output
			== {"project_id": revision.project_id, "revision": revision.number, "source_digest": revision.digest},
			"source": source_hashes(Path(plan.directory).resolve()) == expected,
		}
		evidence = None
		if all(checks.values()):
			evidence = await godot.test(plan)
			checks["native_checks"] = bool(evidence.checks) and evidence.passed
			checks["source_after"] = evidence.file_hashes == expected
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
