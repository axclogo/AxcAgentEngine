"""Explicit host entry points. 显式宿主入口。"""

from .browser import PlaywrightDriver
from .contracts import (
	INTERACTION,
	Assertion,
	Capture,
	Interaction,
	InteractionDriver,
	InteractionPort,
	InteractionSession,
	Observation,
	SessionSpec,
	TestEvidence,
	TestPlan,
	TestStep,
)
from .plugin import interaction_plugin
from .verification import INTERACTION_RULE_SCHEMA, interaction_verifier

__all__ = [
	"INTERACTION",
	"INTERACTION_RULE_SCHEMA",
	"Assertion",
	"Capture",
	"Interaction",
	"InteractionDriver",
	"InteractionPort",
	"InteractionSession",
	"Observation",
	"PlaywrightDriver",
	"SessionSpec",
	"TestEvidence",
	"TestPlan",
	"TestStep",
	"interaction_plugin",
	"interaction_verifier",
]
