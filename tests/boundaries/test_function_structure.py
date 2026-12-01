"""Keep implementation units within the development rules. 按开发规范限制实现单元的规模。"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine"


def functions():
	for path in sorted(ROOT.rglob("*.py")):
		for node in ast.walk(ast.parse(path.read_text())):
			if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
				yield path.relative_to(ROOT), node


def test_all_function_bodies_fit_fifty_physical_lines():
	violations = [
		f"{path}:{node.lineno} {node.name}: {node.end_lineno - node.lineno + 1} lines"
		for path, node in functions()
		if node.end_lineno - node.lineno + 1 > 50
	]
	assert not violations, "\n".join(violations)


def test_all_functions_have_at_most_five_named_parameters():
	violations = []
	for path, node in functions():
		parameters = [
			arg.arg
			for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs)
			if arg.arg not in {"self", "cls"}
		]
		if len(parameters) > 5:
			violations.append(f"{path}:{node.lineno} {node.name}: {parameters}")
	assert not violations, "\n".join(violations)
