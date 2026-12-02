"""Publish explicit tool and shell risk assessment services. 发布显式工具及命令风险评估服务。"""

from pathlib import Path

from axc_agent_engine.extensions.risk import RISK_CLASSIFIER, SHELL_RISK_CLASSIFIER
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.general.governance.risk_guard.plugin import classify_risk
from axc_agent_engine.plugins.general.governance.risk_guard.risk import check_shell_command


def setup(scope: Scope) -> None:
	scope.provide(RISK_CLASSIFIER, classify_risk)
	scope.provide(SHELL_RISK_CLASSIFIER, check_shell_command)


plugin = Plugin(
	load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
	setup,
	services=(RISK_CLASSIFIER, SHELL_RISK_CLASSIFIER),
)
