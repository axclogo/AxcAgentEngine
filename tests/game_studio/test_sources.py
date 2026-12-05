"""Source revisions, archives and public host ownership. 源码版本、归档与公开宿主资源归属。"""

import zipfile

import pytest

from axc_agent_engine.extensions.errors import StateConflictError
from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.general.development.app_project.host import (
	PROJECTS,
	CommitRequest,
	ProjectPort,
	SourceArchive,
	SourceFile,
	SourceRevision,
	SQLiteSourceStore,
	project_plugin,
)


async def test_source_roundtrip_and_reopen(tmp_path):
	store = SQLiteSourceStore(tmp_path / "store")
	source = tmp_path / "source"
	source.mkdir()
	(source / "index.html").write_text("one")
	request = CommitRequest(
		project_id="game",
		directory=str(source),
		files=("index.html",),
		expected_revision=0,
		engine="web",
		design="Jump when space is pressed",
	)
	host = create_host(runtime_plugins=(project_plugin(store),))
	try:
		service: ProjectPort = host.capabilities.require(PROJECTS)
		first: SourceRevision = service.commit(request)
		assert all(isinstance(file, SourceFile) for file in first.files)
		(source / "index.html").write_text("two")
		with pytest.raises(StateConflictError):
			service.commit(request)
		second = service.commit(request.model_copy(update={"expected_revision": 1}))
		assert first.digest != second.digest
		assert service.list_projects() == (second,)
		assert service.list_projects(after="game") == ()
		assert service.diff("game", 1, 2) == {"added": (), "removed": (), "changed": ("index.html",)}
		service.checkout("game", 1, str(tmp_path / "checkout"))
		assert (tmp_path / "checkout/index.html").read_text() == "one"
		archive: SourceArchive = service.archive("game", 2, str(tmp_path / "game.zip"))
		assert service.unpack(archive.path, str(tmp_path / "unpacked")) == second
		assert (tmp_path / "unpacked/index.html").read_text() == "two"
		with pytest.raises(FileExistsError):
			service.checkout("game", 1, str(tmp_path / "checkout"))
	finally:
		await host.close()
	assert store.history("game") == (1, 2)
	store.close()
	reopened = SQLiteSourceStore(tmp_path / "store")
	assert reopened.read("game") == second
	reopened.close()


@pytest.mark.parametrize("name", ["../escape", "/absolute", "a/../b", "a\\b", "./name", "AXC-SOURCE.json"])
def test_source_paths_rejected(tmp_path, name):
	store = SQLiteSourceStore(tmp_path / "store")
	source = tmp_path / "source"
	source.mkdir()
	try:
		with pytest.raises(ValueError):
			store.commit(
				CommitRequest(
					project_id="game", directory=str(source), files=(name,), expected_revision=0, engine="web"
				)
			)
	finally:
		store.close()


def test_corrupt_archive_never_materializes(tmp_path):
	store = SQLiteSourceStore(tmp_path / "store")
	source = tmp_path / "source"
	source.mkdir()
	(source / "index.html").write_text("one")
	try:
		record = store.commit(
			CommitRequest(
				project_id="game", directory=str(source), files=("index.html",), expected_revision=0, engine="web"
			)
		)
		with zipfile.ZipFile(tmp_path / "bad.zip", "w") as archive:
			archive.writestr("AXC-SOURCE.json", record.model_dump_json())
			archive.writestr("index.html", "corrupt")
		with pytest.raises(ValueError, match="hash mismatch"):
			store.unpack(str(tmp_path / "bad.zip"), str(tmp_path / "bad"))
		assert not (tmp_path / "bad").exists()
	finally:
		store.close()


async def test_source_blob_write_failure_cleans_staging(tmp_path, monkeypatch):
	import os

	from axc_agent_engine.host import create_host
	from axc_agent_engine.plugins.general.development.app_project.host import PROJECTS, project_plugin

	source = tmp_path / "source"
	source.mkdir()
	(source / "main.py").write_text("print(1)")
	store = SQLiteSourceStore(tmp_path / "store")
	host = create_host(runtime_plugins=(project_plugin(store),))
	try:
		service: ProjectPort = host.capabilities.require(PROJECTS)
		request = CommitRequest(
			project_id="demo", directory=str(source), files=("main.py",), engine="python", expected_revision=0
		)
		with monkeypatch.context() as patch:

			def fail(*args):
				raise OSError("storage unavailable")

			patch.setattr(os, "replace", fail)
			with pytest.raises(OSError, match="storage unavailable"):
				service.commit(request)
		assert not list(store.blobs.iterdir())
		assert service.list_projects() == ()
		assert service.commit(request).number == 1
	finally:
		await host.close()
		store.close()
