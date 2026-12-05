"""Real Godot import, input, assertions and pack export. 真实 Godot 导入、输入、断言与资源包导出。"""

from pathlib import Path

import pytest

from axc_agent_engine.plugins.game.godot.host import (
	GodotEvidence,
	GodotExport,
	GodotPort,
	GodotRun,
	GodotStep,
	GodotTest,
)


async def test_native_full_flow(godot, godot_project, tmp_path):
	host, service = godot
	assert isinstance(service, GodotPort)
	info = await service.inspect(str(godot_project))
	assert info["name"] == "Fixture" and "Pack" in info["export_presets"]
	assert (await service.import_project(str(godot_project)))["imported"]
	plan = GodotTest(
		directory=str(godot_project),
		steps=(GodotStep(kind="action", name="ui_accept"), GodotStep(kind="assert", property="score", value=1)),
	)
	evidence: GodotEvidence = await service.test(plan)
	assert evidence.passed and evidence.checks[0]["actual"] == 1
	assert service.evidence(evidence.id) == evidence
	failed = await service.test(
		plan.model_copy(update={"steps": (GodotStep(kind="assert", property="score", value=99),)})
	)
	assert not failed.passed
	pack = await service.export(
		GodotExport(directory=str(godot_project), preset="Pack", mode="pack", output=str(tmp_path / "build/game.pck"))
	)
	assert Path(pack["output"]).stat().st_size > 0
	process = await service.run(GodotRun(directory=str(godot_project), lifetime=10))
	await host.close()
	assert host.capabilities is not None
	assert service.runtime.read(process.id).status == "stopped"


async def test_invalid_script_error_is_not_quality_feedback(godot, godot_project):
	_, service = godot
	(godot_project / "main.gd").write_text("this is not gdscript")
	with pytest.raises(RuntimeError):
		await service.import_project(str(godot_project))


async def test_rendered_evidence_and_headless_rejection(godot, godot_project):
	_, service = godot
	plan = GodotTest(directory=str(godot_project), steps=(GodotStep(kind="snapshot"),))
	with pytest.raises(ValueError, match="headless"):
		await service.test(plan)
	evidence = await service.test(plan.model_copy(update={"headless": False}))
	assert Path(evidence.snapshots[0]).read_bytes().startswith(b"\x89PNG")


async def test_missing_preset_and_test_hook_raise(godot, godot_project, tmp_path):
	_, service = godot
	with pytest.raises(RuntimeError):
		await service.export(
			GodotExport(
				directory=str(godot_project), preset="Absent", mode="pack", output=str(tmp_path / "bad-export/game.pck")
			)
		)
	with pytest.raises(RuntimeError):
		await service.test(
			GodotTest(directory=str(godot_project), timeout=3, steps=(GodotStep(kind="call", name="missing"),))
		)
