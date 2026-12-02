"""Local transactional game data behind host authentication. 位于宿主身份认证之后的本地事务游戏数据。"""

import json
import math
import sqlite3
from pathlib import Path
from uuid import uuid4

from axc_agent_engine.extensions.errors import NotFoundError, StateConflictError

from .contracts import Room


def encode(value):
	text = json.dumps(value, ensure_ascii=False, allow_nan=False)
	if len(text.encode()) > 65536:
		raise ValueError("Game payload exceeds 64 KiB")
	return text


class SQLiteGameData:
	def __init__(self, path: Path):
		self._db = sqlite3.connect(path, timeout=1)
		self._db.executescript("""
			CREATE TABLE IF NOT EXISTS game_rooms(id TEXT PRIMARY KEY, game TEXT, body TEXT);
			CREATE TABLE IF NOT EXISTS game_events(seq INTEGER PRIMARY KEY AUTOINCREMENT, room TEXT, body TEXT);
			CREATE INDEX IF NOT EXISTS game_room_events ON game_events(room,seq);
			CREATE TABLE IF NOT EXISTS game_saves(game TEXT,subject TEXT,slot TEXT,rev INTEGER,body TEXT,
				PRIMARY KEY(game,subject,slot));
			CREATE TABLE IF NOT EXISTS game_scores(game TEXT,board TEXT,subject TEXT,value REAL,
				PRIMARY KEY(game,board,subject));
		""")

	def _room(self, player, room_id):
		row = self._db.execute("SELECT body FROM game_rooms WHERE id=? AND game=?", (room_id, player.game)).fetchone()
		if row is None:
			raise NotFoundError("Unknown room in this game")
		return Room.model_validate_json(row[0])

	def _save_room(self, room):
		self._db.execute("UPDATE game_rooms SET body=? WHERE id=?", (room.model_dump_json(), room.id))
		self._event(room.id, {"kind": "room", "room": room.model_dump(mode="json")})
		return room

	def _event(self, room_id, value):
		return self._db.execute("INSERT INTO game_events(room,body) VALUES(?,?)", (room_id, encode(value))).lastrowid

	def create_room(self, player, capacity=4):
		if type(capacity) is not int or not 1 <= capacity <= 32:
			raise ValueError("Room capacity must be between 1 and 32")
		room = Room(
			id=uuid4().hex,
			game=player.game,
			owner=player.subject,
			capacity=capacity,
			revision=1,
			members=(player.subject,),
			state={},
		)
		with self._db:
			self._db.execute("INSERT INTO game_rooms VALUES(?,?,?)", (room.id, room.game, room.model_dump_json()))
			self._event(room.id, {"kind": "room", "room": room.model_dump(mode="json")})
		return room

	def join(self, player, room_id):
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			room = self._room(player, room_id)
			if room.closed:
				raise StateConflictError("Room is closed")
			if player.subject in room.members:
				return room
			if len(room.members) >= room.capacity:
				raise StateConflictError("Room is full")
			return self._save_room(
				room.model_copy(update={"members": (*room.members, player.subject), "revision": room.revision + 1})
			)

	def _member(self, player, room_id):
		room = self._room(player, room_id)
		if room.closed or player.subject not in room.members:
			raise PermissionError("Player is not an active member of this room")
		return room

	def leave(self, player, room_id):
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			room = self._member(player, room_id)
			members = tuple(item for item in room.members if item != player.subject)
			owner = members[0] if members and room.owner == player.subject else room.owner
			return self._save_room(
				room.model_copy(
					update={"members": members, "owner": owner, "closed": not members, "revision": room.revision + 1}
				)
			)

	def rooms(self, game):
		rows = self._db.execute("SELECT body FROM game_rooms WHERE game=? ORDER BY id", (game,))
		return tuple(room for row in rows if not (room := Room.model_validate_json(row[0])).closed)

	def update_room(self, player, room_id, expected_revision, state):
		encode(state)
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			room = self._member(player, room_id)
			if room.owner != player.subject:
				raise PermissionError("Only the current room owner can replace shared state")
			if room.revision != expected_revision:
				raise StateConflictError("Room revision changed")
			return self._save_room(
				Room.model_validate({**room.model_dump(), "state": state, "revision": room.revision + 1})
			)

	def send(self, player, room_id, payload):
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			self._member(player, room_id)
			return self._event(room_id, {"kind": "message", "subject": player.subject, "payload": payload})

	def events(self, player, room_id, after=0):
		self._member(player, room_id)
		if after < 0:
			raise ValueError("Event cursor must be nonnegative")
		rows = self._db.execute(
			"SELECT seq,body FROM game_events WHERE room=? AND seq>? ORDER BY seq LIMIT 100", (room_id, after)
		)
		return tuple({"sequence": row[0], **json.loads(row[1])} for row in rows)

	def save(self, player, slot, expected_revision, value):
		body = encode(value)
		if not slot or type(expected_revision) is not int or expected_revision < 0:
			raise ValueError("Save requires a slot and nonnegative revision")
		key = (player.game, player.subject, slot)
		with self._db:
			self._db.execute("BEGIN IMMEDIATE")
			row = self._db.execute("SELECT rev FROM game_saves WHERE game=? AND subject=? AND slot=?", key).fetchone()
			if (row[0] if row else 0) != expected_revision:
				raise StateConflictError("Save revision changed")
			self._db.execute("INSERT OR REPLACE INTO game_saves VALUES(?,?,?,?,?)", (*key, expected_revision + 1, body))
		return expected_revision + 1

	def load(self, player, slot):
		row = self._db.execute(
			"SELECT rev,body FROM game_saves WHERE game=? AND subject=? AND slot=?", (player.game, player.subject, slot)
		).fetchone()
		if row is None:
			raise NotFoundError("Unknown save slot")
		return {"revision": row[0], "value": json.loads(row[1])}

	def score(self, player, board, value):
		if not board or not math.isfinite(value):
			raise ValueError("Leaderboard requires a name and a finite score")
		with self._db:
			self._db.execute(
				"INSERT INTO game_scores VALUES(?,?,?,?) ON CONFLICT(game,board,subject) "
				"DO UPDATE SET value=MAX(value,excluded.value)",
				(player.game, board, player.subject, value),
			)

	def leaderboard(self, game, board, limit=20):
		if type(limit) is not int or not 1 <= limit <= 100:
			raise ValueError("Leaderboard limit must be between 1 and 100")
		rows = self._db.execute(
			"SELECT subject,value FROM game_scores WHERE game=? AND board=? ORDER BY value DESC,subject ASC LIMIT ?",
			(game, board, limit),
		)
		return tuple({"rank": index + 1, "subject": row[0], "score": row[1]} for index, row in enumerate(rows))

	def close(self):
		self._db.close()
