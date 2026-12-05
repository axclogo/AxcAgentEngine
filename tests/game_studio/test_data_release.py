"""Game data and filesystem publication without launching applications. 不启动应用的游戏数据与文件交付测试。"""

import asyncio

import pytest

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError
from axc_agent_engine.host import create_host
from axc_agent_engine.plugins.game.game_services.host import (
	GAME_DATA,
	GameDataPort,
	Player,
	Room,
	SQLiteGameData,
	game_data_plugin,
)
from axc_agent_engine.plugins.general.development.app_release.host import (
	RELEASES,
	DirectoryPublisher,
	Publication,
	Publisher,
	Release,
	ReleasePort,
	ReleaseRequest,
	release_plugin,
)


async def test_players_rooms_saves_and_reopen(tmp_path):
	store = SQLiteGameData(tmp_path / "players.db")
	host = create_host(runtime_plugins=(game_data_plugin(store),))
	service: GameDataPort = host.capabilities.require(GAME_DATA)
	alice, bob, foreign = (
		Player(game="game", subject="a"),
		Player(game="game", subject="b"),
		Player(game="other", subject="a"),
	)
	try:
		room: Room = service.create_room(alice, capacity=2)
		room = service.join(bob, room.id)
		with pytest.raises(StateConflictError):
			service.join(Player(game="game", subject="c"), room.id)
		with pytest.raises(NotFoundError):
			service.join(foreign, room.id)
		with pytest.raises(PermissionError):
			service.update_room(bob, room.id, room.revision, {})
		room = service.update_room(alice, room.id, room.revision, {"scene": "level1"})
		sequence = service.send(bob, room.id, {"action": "jump"})
		assert service.events(alice, room.id, sequence - 1)[0]["payload"] == {"action": "jump"}
		assert service.leave(alice, room.id).owner == "b"
		assert service.leave(bob, room.id).closed and not service.rooms("game")
		service.save(alice, "slot", 0, {"level": 1})
		with pytest.raises(StateConflictError):
			service.save(alice, "slot", 0, {})
		with pytest.raises(NotFoundError):
			service.load(bob, "slot")
		service.score(alice, "points", 3)
		service.score(alice, "points", 2)
		service.score(bob, "points", 4)
		assert service.leaderboard("game", "points")[0]["subject"] == "b"
	finally:
		await host.close()
	assert store.load(alice, "slot")["value"] == {"level": 1}
	store.close()
	reopened = SQLiteGameData(tmp_path / "players.db")
	assert reopened.load(alice, "slot")["revision"] == 1
	reopened.close()


def release_request(tmp_path):
	build = tmp_path / "build"
	build.mkdir()
	(build / "index.html").write_text("<h1>game</h1>")
	return ReleaseRequest(
		directory=str(build), files=("index.html",), source_digest="revision-1", entrypoint="index.html"
	)


async def test_local_release_reopen_and_no_implicit_authorization(tmp_path):
	request = release_request(tmp_path)
	publisher = DirectoryPublisher(tmp_path / "delivery")
	assert isinstance(publisher, Publisher)
	host = create_host(runtime_plugins=(release_plugin(tmp_path / "releases", publisher),))
	service: ReleasePort = host.capabilities.require(RELEASES)
	record: Release = service.prepare(request)
	assert service.list_releases() == (record,)
	with pytest.raises(PermissionError):
		await service.publish(record.id)
	await host.close()
	host = create_host(runtime_plugins=(release_plugin(tmp_path / "releases", publisher, allow_publish=True),))
	try:
		service: ReleasePort = host.capabilities.require(RELEASES)
		published = await service.publish(record.id)
		assert published.status == "ready" and published.publication.location.startswith("file://")
		assert (tmp_path / "delivery" / record.id / "index.html").read_text() == "<h1>game</h1>"
		with pytest.raises(StateConflictError):
			await service.publish(record.id)
	finally:
		await host.close()


class LostReplyPublisher:
	def __init__(self):
		self.submissions = []
		self.queries = []

	async def submit(self, request_id, release):
		self.submissions.append(request_id)
		raise ConnectionError("Reply lost after external mutation")

	async def query(self, request_id):
		self.queries.append(request_id)
		return Publication(job_id="original-job", status="ready", location="https://fixture.invalid/game")

	async def cancel(self, request_id):
		return Publication(job_id="original-job", status="cancelled")


async def test_unknown_publication_only_queries_original_request(tmp_path):
	publisher = LostReplyPublisher()
	request = release_request(tmp_path)
	host = create_host(runtime_plugins=(release_plugin(tmp_path / "releases", publisher, allow_publish=True),))
	service: ReleasePort = host.capabilities.require(RELEASES)
	record: Release = service.prepare(request)
	with pytest.raises(ConnectionError):
		await service.publish(record.id)
	assert service.read(record.id).status == "unknown"
	await host.close()
	host = create_host(runtime_plugins=(release_plugin(tmp_path / "releases", publisher, allow_publish=True),))
	try:
		service: ReleasePort = host.capabilities.require(RELEASES)
		with pytest.raises(StateConflictError):
			await service.publish(record.id)
		assert (await service.reconcile(record.id)).status == "ready"
		assert publisher.submissions == publisher.queries == [record.id]
	finally:
		await host.close()


async def test_release_shutdown_retains_unknown_effect(tmp_path):
	entered = asyncio.Event()

	class PendingPublisher(LostReplyPublisher):
		async def submit(self, request_id, release):
			entered.set()
			await asyncio.Event().wait()

	host = create_host(runtime_plugins=(release_plugin(tmp_path / "releases", PendingPublisher(), allow_publish=True),))
	service: ReleasePort = host.capabilities.require(RELEASES)
	record = service.prepare(release_request(tmp_path))
	call = asyncio.create_task(service.publish(record.id))
	await entered.wait()
	await host.close()
	with pytest.raises(asyncio.CancelledError):
		await call
	assert service.read(record.id).status == "unknown"


async def test_failed_prepare_has_no_partial_release(tmp_path):
	request = release_request(tmp_path).model_copy(update={"files": ("index.html", "missing")})
	host = create_host(
		runtime_plugins=(release_plugin(tmp_path / "releases", DirectoryPublisher(tmp_path / "delivery")),)
	)
	try:
		service: ReleasePort = host.capabilities.require(RELEASES)
		with pytest.raises(FileNotFoundError):
			service.prepare(request)
		assert service.list_releases() == ()
		assert not list((tmp_path / "releases").iterdir())
	finally:
		await host.close()


async def test_publication_copies_only_manifest_files_and_rejects_invalid_ids(tmp_path):
	from pathlib import Path

	publisher = DirectoryPublisher(tmp_path / "delivery")
	assert isinstance(publisher, Publisher)
	host = create_host(runtime_plugins=(release_plugin(tmp_path / "releases", publisher, allow_publish=True),))
	try:
		service: ReleasePort = host.capabilities.require(RELEASES)
		record = service.prepare(release_request(tmp_path))
		(Path(record.directory) / "debug-secret.txt").write_text("excluded")
		with pytest.raises(ValueError, match="Invalid publication ID"):
			await publisher.submit("../outside", record)
		assert not (tmp_path / "outside").exists()
		published = await service.publish(record.id)
		assert published.status == "ready"
		assert sorted(path.name for path in (publisher.root / record.id).iterdir()) == [
			"AXC-RELEASE.json",
			"index.html",
		]
		assert (await publisher.query(record.id)).status == "ready"
	finally:
		await host.close()


async def test_publisher_validates_staged_content_before_publication(tmp_path):
	from pathlib import Path

	publisher = DirectoryPublisher(tmp_path / "delivery")
	assert isinstance(publisher, Publisher)
	host = create_host(runtime_plugins=(release_plugin(tmp_path / "releases", publisher),))
	try:
		record = host.capabilities.require(RELEASES).prepare(release_request(tmp_path))
		(Path(record.directory) / "index.html").write_text("changed")
		with pytest.raises(ValueError, match="changed after preparation"):
			await publisher.submit(record.id, record)
		assert list(publisher.root.iterdir()) == []
	finally:
		await host.close()


async def test_failed_prepare_record_write_leaves_no_orphan_and_can_retry(tmp_path, monkeypatch):
	from pathlib import Path

	root = tmp_path / "releases"
	request = release_request(tmp_path)
	host = create_host(runtime_plugins=(release_plugin(root, DirectoryPublisher(tmp_path / "delivery")),))
	original = Path.write_text

	def fail_record(path, content, *args, **kwargs):
		if path.name in {"release.json", "release.tmp"}:
			raise OSError("record storage full")
		return original(path, content, *args, **kwargs)

	try:
		service: ReleasePort = host.capabilities.require(RELEASES)
		with monkeypatch.context() as patch:
			patch.setattr(Path, "write_text", fail_record)
			with pytest.raises(OSError, match="record storage full"):
				service.prepare(request)
		assert list(root.iterdir()) == []
		record: Release = service.prepare(request)
		assert service.read(record.id) == record
		assert (Path(record.directory) / "index.html").read_text() == "<h1>game</h1>"
	finally:
		await host.close()
