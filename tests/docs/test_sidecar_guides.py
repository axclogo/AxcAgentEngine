"""Each application guide names its actual public import surface. 每个应用指南列明实际公开导入边界。"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_sidecar_guides_describe_current_exports_not_private_prompt_helpers():
	sidecar = ROOT / "axc_agent_engine/sidecar"
	index = (sidecar / "README.md").read_text()
	for init in sidecar.glob("*/__init__.py"):
		name = init.parent.name
		text = (init.parent / "README.md").read_text()
		assert f"axc_agent_engine.sidecar.{name}" in text and f"axc_agent_engine.sidecar.{name}" in index
		declared = next(
			ast.literal_eval(node.value)
			for node in ast.parse(init.read_text()).body
			if isinstance(node, ast.Assign)
			and any(isinstance(target, ast.Name) and target.id == "__all__" for target in node.targets)
		)
		row = next(line for line in text.splitlines() if line.startswith("公开导出 / Exports:"))
		assert set(row.split("`")[1::2]) == set(declared)
