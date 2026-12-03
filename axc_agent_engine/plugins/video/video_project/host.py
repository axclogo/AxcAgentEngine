"""Explicit optional host API; no automatic activation. 显式可选宿主接口，不自动激活。"""

from .contracts import (
	EDITING,
	PROJECTS,
	Annotation,
	Asset,
	Character,
	Clip,
	EditCommand,
	EditReceipt,
	EditState,
	Project,
	ProjectEditingPort,
	ProjectPort,
	Revision,
	Scene,
	Shot,
	editing_protocol,
)
from .plugin import (
	VideoProjectPlugin,
	project_editing_plugin,
	project_plugin,
)
from .store import (
	SQLiteProjectStore,
)

__all__ = [
	"EDITING",
	"PROJECTS",
	"Annotation",
	"Asset",
	"Character",
	"Clip",
	"EditCommand",
	"EditReceipt",
	"EditState",
	"Project",
	"ProjectEditingPort",
	"ProjectPort",
	"Revision",
	"SQLiteProjectStore",
	"Scene",
	"Shot",
	"VideoProjectPlugin",
	"editing_protocol",
	"project_editing_plugin",
	"project_plugin",
]
