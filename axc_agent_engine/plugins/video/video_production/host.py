"""Explicit optional host API; no automatic activation. 显式可选宿主接口，不自动激活。"""

from .contracts import (
	PRODUCTION,
	ProductionPort,
	ProductionRecord,
	ProductionSpec,
)
from .plugin import (
	VideoProductionPlugin,
	production_plugin,
)
from .store import (
	SQLiteProductionStore,
)
from .verification import PRODUCTION_RULE_SCHEMA, production_verifier

__all__ = [
	"PRODUCTION",
	"PRODUCTION_RULE_SCHEMA",
	"ProductionPort",
	"ProductionRecord",
	"ProductionSpec",
	"SQLiteProductionStore",
	"VideoProductionPlugin",
	"production_plugin",
	"production_verifier",
]
