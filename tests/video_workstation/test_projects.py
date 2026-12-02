"""Project history and reference integrity. 项目历史与引用完整性。"""

import pytest
from pydantic import ValidationError

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError
from axc_agent_engine.plugins.video.video_project.host import Project, Scene, Shot, SQLiteProjectStore


def test_history_restore_conflicts_and_restart(tmp_path):
	path = tmp_path / "projects.db"
	store = SQLiteProjectStore(path)
	first = Project(id="film", title="First")
	try:
		assert store.save(first, 0).number == 1
		assert store.save(Project(id="film", title="Second"), 1).number == 2
		with pytest.raises(StateConflictError):
			store.save(first, 1)
		assert store.restore("film", 1, 2).number == 3
		assert store.history("film") == (1, 2, 3)
		assert store.read("film", 2).project.title == "Second"
	finally:
		store.close()
	store = SQLiteProjectStore(path)
	try:
		assert store.read("film").project == first
		with pytest.raises(NotFoundError):
			store.read("missing")
	finally:
		store.close()


def test_project_rejects_duplicate_entities_and_missing_references():
	with pytest.raises(ValidationError, match="Duplicate"):
		Project(id="film", title="Film", scenes=(Scene(id="s", description="x"), Scene(id="s", description="y")))
	with pytest.raises(ValidationError, match="missing scene"):
		Project(id="film", title="Film", shots=(Shot(id="shot", scene_id="absent", prompt="blue", duration=1),))
	with pytest.raises(ValidationError):
		Shot(id="shot", scene_id="s", prompt="blue", duration=float("nan"))
