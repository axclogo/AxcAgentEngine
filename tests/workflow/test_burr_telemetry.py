"""Burr telemetry opt-in across import order and runtimes. 验证不同导入顺序和运行实例的 Burr 遥测开关。"""

import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from axc_agent_engine.adapters.workflow.burr_runtime import BurrWorkflowRuntime
from axc_agent_engine.host import InvalidArgumentError


@pytest.mark.skipif(importlib.util.find_spec("burr") is None, reason="Burr extra is not installed")
@pytest.mark.parametrize("mode", ["fresh", "imported", "disabled"])
def test_real_burr_sends_only_for_explicit_opt_in_with_isolated_home(tmp_path, mode):
	environment = dict(os.environ)
	environment.pop("BURR_TELEMETRY_ENABLED", None)
	environment["HOME"] = str(tmp_path)
	environment["PYTHONPATH"] = str(Path(__file__).resolve().parents[2])
	probe = Path(__file__).with_name("burr_telemetry_probe.py")
	result = subprocess.run(
		[sys.executable, "-B", str(probe), mode],
		check=False,
		env=environment,
		cwd=tmp_path,
		text=True,
		capture_output=True,
		timeout=30,
	)
	assert result.returncode == 0, result.stdout + result.stderr
	assert json.loads(result.stdout)["events"] > 0
	assert "Traceback" not in result.stderr


@pytest.mark.parametrize("value", [None, "false", 0, 1])
def test_burr_telemetry_switch_requires_boolean(value):
	with pytest.raises(InvalidArgumentError, match="telemetry_enabled"):
		BurrWorkflowRuntime(telemetry_enabled=value)
