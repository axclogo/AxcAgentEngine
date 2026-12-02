"""Transport-independent player, room, save and ranking contracts. 与传输无关的玩家、房间、存档及排名契约。"""

from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from axc_agent_engine.kernel import ServiceKey


class Player(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	game: str = Field(min_length=1)
	subject: str = Field(min_length=1)


class Room(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True)
	id: str
	game: str
	owner: str
	capacity: int
	revision: int
	members: tuple[str, ...]
	state: dict[str, JsonValue]
	closed: bool = False


@runtime_checkable
class GameDataPort(Protocol):
	def create_room(self, player: Player, capacity: int = 4) -> Room: ...
	def join(self, player: Player, room_id: str) -> Room: ...
	def leave(self, player: Player, room_id: str) -> Room: ...
	def rooms(self, game: str) -> tuple[Room, ...]: ...
	def update_room(self, player: Player, room_id: str, expected_revision: int, state: dict) -> Room: ...
	def send(self, player: Player, room_id: str, payload: dict) -> int: ...
	def events(self, player: Player, room_id: str, after: int = 0) -> tuple[dict, ...]: ...
	def save(self, player: Player, slot: str, expected_revision: int, value: dict) -> int: ...
	def load(self, player: Player, slot: str) -> dict: ...
	def score(self, player: Player, board: str, value: float) -> None: ...
	def leaderboard(self, game: str, board: str, limit: int = 20) -> tuple[dict, ...]: ...


GAME_DATA = ServiceKey[GameDataPort]("game.data.v1", GameDataPort)
