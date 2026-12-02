"""Program loop service composition. 程序循环服务装配。"""

from pathlib import Path

from axc_agent_engine.extensions.programs import PROGRAM_LOOP_FACTORY
from axc_agent_engine.extensions.runtime_services import TOOL_EXECUTOR
from axc_agent_engine.kernel import Plugin, Scope, load_manifest

from .loop import ProgramLoop


def setup(scope: Scope) -> None:
	scope.require(TOOL_EXECUTOR)
	scope.provide(PROGRAM_LOOP_FACTORY, ProgramLoop)


plugin = Plugin(
	load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
	setup,
	services=(PROGRAM_LOOP_FACTORY, TOOL_EXECUTOR),
)
