"""Keep published navigation and example boundaries executable. 保持文档导航和示例边界可验证。"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_local_document_links_resolve():
	paths = [ROOT / "README.md", ROOT / "CHANGELOG.md", *(ROOT / "docs").rglob("*.md")]
	paths.extend((ROOT / "examples").rglob("README*.md"))
	for path in paths:
		prose = re.sub(r"```.*?```", "", path.read_text(), flags=re.DOTALL)
		prose = re.sub(r"`[^`]*`", "", prose)
		for target in re.findall(r"\[[^\]]*\]\(([^ )]+)", prose):
			local = target.split("#", 1)[0]
			if local and "://" not in local and not local.startswith("mailto:"):
				assert (path.parent / local).exists(), (path, target)


def test_examples_do_not_import_task_or_runtime_implementations():
	for path in (ROOT / "examples").rglob("*.py"):
		for node in ast.walk(ast.parse(path.read_text())):
			if isinstance(node, ast.ImportFrom):
				assert not any(part in (node.module or "") for part in (".domain.", ".bundles.", ".adapters.")), path


def test_example_functions_follow_size_rules():
	for path in (ROOT / "examples").rglob("*.py"):
		for node in ast.walk(ast.parse(path.read_text())):
			if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
				assert node.end_lineno - node.lineno + 1 <= 50, (path, node.name)
