"""Keep plugin packaging and kernel independence enforceable. 保证插件目录和内核独立边界可检查。"""

import ast
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine"


def test_plugin_root_has_no_shared_implementation():
	assert {path.name for path in (ROOT / "plugins").glob("*.py")} == {"__init__.py"}


def test_each_plugin_has_entry_point_and_bilingual_readmes():
	for directory in (ROOT / "plugins").iterdir():
		if not directory.is_dir() or directory.name.startswith("_"):
			continue
		for filename in ("__init__.py", "plugin.py", "manifest.json", "README.md", "README.zh-CN.md"):
			assert (directory / filename).is_file(), f"{directory.name}/{filename} missing"
		for filename in ("README.md", "README.zh-CN.md"):
			assert len((directory / filename).read_text()) > 150


def test_kernel_imports_only_standard_library_and_itself():
	for path in (ROOT / "kernel").rglob("*.py"):
		for node in ast.walk(ast.parse(path.read_text())):
			if isinstance(node, ast.ImportFrom) and node.level:
				continue
			names = []
			if isinstance(node, ast.ImportFrom):
				names = [node.module or ""]
			elif isinstance(node, ast.Import):
				names = [item.name for item in node.names]
			for name in names:
				assert name.startswith("axc_agent_engine.kernel") or name.split(".")[0] in sys.stdlib_module_names


def test_kernel_import_does_not_load_business_components():
	code = """
import sys
from axc_agent_engine.kernel import Kernel
for name in sys.modules:
    if name.startswith('axc_agent_engine.'):
        assert name == 'axc_agent_engine._version' or name.startswith('axc_agent_engine.kernel'), name
assert Kernel
"""
	subprocess.run([sys.executable, "-S", "-c", code], check=True, capture_output=True, text=True)


def test_public_exports_remain_discoverable_and_reject_unknown_names():
	import pytest

	import axc_agent_engine

	assert set(axc_agent_engine.__all__) <= set(dir(axc_agent_engine))
	assert axc_agent_engine.Kernel is axc_agent_engine.Kernel
	with pytest.raises(AttributeError, match="missing_export"):
		_ = axc_agent_engine.missing_export


def test_documented_package_imports_resolve_after_directory_migration():
	documents = [*ROOT.parent.glob("README*.md"), *(ROOT.parent / "docs").rglob("*.md")]
	documents.extend((ROOT / "plugins").rglob("README*.md"))
	for path in documents:
		for module in re.findall(r"^from (axc_agent[\w.]*) import", path.read_text(), re.MULTILINE):
			target = ROOT.parent.joinpath(*module.split("."))
			assert target.with_suffix(".py").is_file() or (target / "__init__.py").is_file(), (path, module)
