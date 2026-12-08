"""Keep implementation units within the development rules. 按开发规范限制实现单元的规模。"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine"

# The user-approved manual-call contract keeps config/workspace/options explicit; the decorator mirrors ToolDeclaration.
# 用户批准的手动调用契约显式保留 config/workspace/options；装饰器与 ToolDeclaration 字段一一对应。
AUTHORIZED_PARAMETER_LIMITS = {
	("extensions/agent_ports.py", "call_tool"): 6,
	("plugins/runtime/agent_runtime/host.py", "call_tool"): 6,
	("extensions/tool.py", "tool"): 10,
}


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
		limit = AUTHORIZED_PARAMETER_LIMITS.get((str(path), node.name), 5)
		if len(parameters) > limit:
			violations.append(f"{path}:{node.lineno} {node.name}: {parameters}")
	assert not violations, "\n".join(violations)


def test_exception_handlers_name_specific_error_types():
	violations = []
	for path in sorted(ROOT.rglob("*.py")):
		for node in ast.walk(ast.parse(path.read_text())):
			if not isinstance(node, ast.ExceptHandler):
				continue
			if node.type is None:
				violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: bare except")
				continue
			for error_type in ast.walk(node.type):
				name = getattr(error_type, "id", getattr(error_type, "attr", ""))
				if name in {"Exception", "BaseException"}:
					violations.append(f"{path.relative_to(ROOT)}:{node.lineno}: {name}")
	assert not violations, "\n".join(violations)
