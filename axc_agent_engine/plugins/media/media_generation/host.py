"""Explicit optional host API; no automatic activation. 显式可选宿主接口，不自动激活。"""

from .catalog import CatalogProvider, ModelCapability
from .contracts import (
	GENERATION,
	GENERATION_BATCHES,
	GenerationBatch,
	GenerationBatchPort,
	GenerationJob,
	GenerationObservation,
	GenerationPort,
	GenerationProposal,
	GenerationProvider,
	GenerationRequest,
	GenerationResult,
	Quote,
)
from .plugin import (
	MediaGenerationPlugin,
	generation_batches_plugin,
	generation_plugin,
)
from .service import (
	GenerationService,
)
from .store import (
	SQLiteJobStore,
)

__all__ = [
	"GENERATION",
	"GENERATION_BATCHES",
	"CatalogProvider",
	"GenerationBatch",
	"GenerationBatchPort",
	"GenerationJob",
	"GenerationObservation",
	"GenerationPort",
	"GenerationProposal",
	"GenerationProvider",
	"GenerationRequest",
	"GenerationResult",
	"GenerationService",
	"MediaGenerationPlugin",
	"ModelCapability",
	"Quote",
	"SQLiteJobStore",
	"generation_batches_plugin",
	"generation_plugin",
]
