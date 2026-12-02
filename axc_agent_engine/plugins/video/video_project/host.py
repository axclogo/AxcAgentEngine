"""Explicit optional host API; no automatic activation. 显式可选宿主接口，不自动激活。"""

from .contracts import (
	PROJECTS,
	Annotation,
	Asset,
	Character,
	Clip,
	Project,
	ProjectPort,
	Revision,
	Scene,
	Shot,
)
from .plugin import (
	VideoProjectPlugin,
	project_plugin,
)
from .store import (
	SQLiteProjectStore,
)

__all__ = [
	"PROJECTS",
	"Annotation",
	"Asset",
	"Character",
	"Clip",
	"Project",
	"ProjectPort",
	"Revision",
	"SQLiteProjectStore",
	"Scene",
	"Shot",
	"VideoProjectPlugin",
	"project_plugin",
]
