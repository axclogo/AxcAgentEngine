"""Explicit local preview commands without execution on import. 显式本地预览命令，导入时不执行。"""

import sys
from pathlib import Path

from .contracts import LaunchSpec


def static_launch(directory: str, port: int, *, lifetime: float = 300) -> LaunchSpec:
	return LaunchSpec(
		argv=(sys.executable, str(Path(__file__).with_name("static_server.py")), directory, str(port)),
		cwd=directory,
		ready_text=f"AXC_READY:{port}",
		ready_port=port,
		lifetime=lifetime,
		label="static-preview",
	)
