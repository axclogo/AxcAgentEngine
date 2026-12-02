"""Check distribution namespaces in fresh processes. 在独立进程中检查发行包分类命名空间。"""

import importlib.util
import json
import subprocess
import sys
from pathlib import Path

from tests.plugin_inventory import discover_plugins

ROOT = Path(__file__).resolve().parents[2] / "axc_agent_engine/plugins"
PACKAGES = discover_plugins(ROOT)


def test_removed_flat_packages_have_no_compatibility_imports():
	for package in PACKAGES:
		assert importlib.util.find_spec(f"axc_agent_engine.plugins.{package.entries[0].package_id}") is None


def test_importing_categories_does_not_import_plugin_implementations():
	categories = sorted(
		{
			".".join(("axc_agent_engine.plugins", *parent.parts))
			for package in PACKAGES
			for parent in package.relative_path.parents
		}
	)
	code = """
import importlib, json, sys
categories, plugins = json.loads(sys.argv[1])
for category in categories:
    importlib.import_module(category)
for name in sys.modules:
    assert not any(name == plugin or name.startswith(plugin + '.') for plugin in plugins), name
"""
	subprocess.run(
		[sys.executable, "-c", code, json.dumps((categories, [package.module for package in PACKAGES]))],
		check=True,
		capture_output=True,
		text=True,
	)
