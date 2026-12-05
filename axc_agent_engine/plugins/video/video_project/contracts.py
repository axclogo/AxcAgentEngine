"""Public versioned project contracts. 公开的版本化项目契约。"""

from typing import Annotated, Literal, Protocol, Self, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.media.media_processing.contracts import CropRegion, Timeline


class Document(BaseModel):
	model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Character(Document):
	id: str = Field(min_length=1)
	name: str = Field(min_length=1)
	description: str = ""
	references: tuple[str, ...] = ()


class Scene(Document):
	id: str = Field(min_length=1)
	description: str = Field(min_length=1)
	references: tuple[str, ...] = ()


class Shot(Document):
	id: str = Field(min_length=1)
	scene_id: str
	prompt: str = Field(min_length=1)
	duration: float = Field(gt=0)
	characters: tuple[str, ...] = ()
	asset_id: str | None = None
	audio_volume: float = Field(default=1, ge=0, le=2)
	image_prompt: str = ""
	narration: str = ""
	dialogue: str = ""
	framing: str = ""
	camera: str = ""
	movement: str = ""
	references: tuple[str, ...] = ()
	first_frame: str | None = None
	last_frame: str | None = None


class Asset(Document):
	id: str = Field(min_length=1)
	kind: Literal["image", "video", "audio", "subtitle"]
	path: str = Field(min_length=1)
	sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
	source: str = Field(min_length=1)
	license: str = ""
	generation_job_id: str | None = None


class Annotation(Document):
	id: str = Field(min_length=1)
	asset_id: str
	text: str = Field(min_length=1)
	start: float | None = Field(default=None, ge=0)
	end: float | None = Field(default=None, ge=0)
	region: CropRegion | None = None
	resolved: bool = False

	@model_validator(mode="after")
	def interval(self):
		if self.end is not None and (self.start is None or self.end < self.start):
			raise ValueError("Annotation end requires a preceding start")
		return self


class Clip(Document):
	asset_id: str
	start: float = Field(default=0, ge=0)
	duration: float = Field(gt=0)
	crop: CropRegion | None = None
	audio_volume: float = Field(default=1, ge=0, le=2)


class Project(Document):
	id: str = Field(min_length=1)
	title: str = Field(min_length=1)
	script: str = ""
	characters: tuple[Character, ...] = ()
	scenes: tuple[Scene, ...] = ()
	shots: tuple[Shot, ...] = ()
	assets: tuple[Asset, ...] = ()
	timeline: tuple[Clip, ...] = ()
	edit_timeline: Timeline | None = None
	style: str = ""
	annotations: tuple[Annotation, ...] = ()

	@model_validator(mode="after")
	def validate_references(self) -> Self:
		self._validate_edit_timeline()
		self._validate_media_references()
		groups = (self.characters, self.scenes, self.shots, self.assets)
		for group in groups:
			if len({item.id for item in group}) != len(group):
				raise ValueError("Duplicate project entity ID")
		characters, scenes, _, assets = ({item.id for item in group} for group in groups)
		for shot in self.shots:
			if shot.scene_id not in scenes or not set(shot.characters) <= characters:
				raise ValueError(f"Shot {shot.id} references missing scene/characters")
			if shot.asset_id is not None and shot.asset_id not in assets:
				raise ValueError(f"Shot {shot.id} references missing asset")
		for character in self.characters:
			if not set(character.references) <= assets:
				raise ValueError(f"Character {character.id} references missing assets")
		if any(clip.asset_id not in assets for clip in self.timeline):
			raise ValueError("Timeline references missing asset")
		visual = {asset.id for asset in self.assets if asset.kind in ("video", "image")}
		if any(clip.asset_id not in visual for clip in self.timeline):
			raise ValueError("Timeline clips require video or image assets")
		if any(shot.asset_id is not None and shot.asset_id not in visual for shot in self.shots):
			raise ValueError("Shot assets require video or image assets")
		return self

	def _validate_media_references(self):
		assets = {asset.id: asset for asset in self.assets}
		if len({annotation.id for annotation in self.annotations}) != len(self.annotations):
			raise ValueError("Duplicate annotation ID")
		if any(annotation.asset_id not in assets for annotation in self.annotations):
			raise ValueError("Annotation references a missing asset")
		referenced: tuple[Shot | Scene, ...] = (*self.shots, *self.scenes)
		for item in referenced:
			if not set(item.references) <= assets.keys():
				raise ValueError("Shot or scene references a missing asset")
		for shot in self.shots:
			for identifier in (shot.first_frame, shot.last_frame):
				if identifier is not None and (identifier not in assets or assets[identifier].kind != "image"):
					raise ValueError("First and last frames require image assets")

	def _validate_edit_timeline(self):
		if self.edit_timeline is None:
			return
		if self.timeline:
			raise ValueError("Choose an ordered timeline or an edit timeline")
		assets = {asset.id: asset for asset in self.assets}
		for clip in self.edit_timeline.clips:
			if clip.source is None:
				continue
			if clip.source not in assets:
				raise ValueError("Edit timeline references a missing asset")
			kinds = ("audio", "video") if clip.kind == "audio" else (clip.kind,)
			if assets[clip.source].kind not in kinds:
				raise ValueError("Edit timeline source kind does not match the clip")


class Revision(Document):
	number: int = Field(ge=1)
	project: Project


@runtime_checkable
class ProjectPort(Protocol):
	def read(self, project_id: str, revision: int | None = None) -> Revision: ...
	def save(self, project: Project, expected_revision: int) -> Revision: ...
	def history(self, project_id: str) -> tuple[int, ...]: ...
	def restore(self, project_id: str, revision: int, expected_revision: int) -> Revision: ...


PROJECTS = ServiceKey[ProjectPort]("video.projects.v1", ProjectPort)


class PatchOperation(Document):
	model_config = ConfigDict(extra="ignore")
	path: str = Field(pattern=r"^(?:/(?:[^~]|~[01])*)*$")


class PatchValue(PatchOperation):
	op: Literal["add", "replace", "test"]
	value: JsonValue


class PatchRemove(PatchOperation):
	op: Literal["remove"]


class PatchTransfer(PatchOperation):
	op: Literal["move", "copy"]
	from_: str = Field(alias="from", pattern=r"^(?:/(?:[^~]|~[01])*)*$")


JsonPatchOperation = Annotated[PatchValue | PatchRemove | PatchTransfer, Field(discriminator="op")]


class EditCommand(Document):
	protocol: Literal["axc.video.edit/1"] = "axc.video.edit/1"
	command_id: str = Field(min_length=1)
	project_id: str = Field(min_length=1)
	expected_revision: int = Field(ge=1, strict=True)
	actor: str = Field(min_length=1)
	action: Literal["apply", "undo", "redo"]
	patch: tuple[JsonPatchOperation, ...] = ()
	target_command_id: str | None = Field(default=None, min_length=1)

	@model_validator(mode="after")
	def action_payload(self) -> Self:
		if self.action == "apply" and (not self.patch or self.target_command_id is not None):
			raise ValueError("Apply requires a patch and no target_command_id")
		if self.action != "apply" and (self.patch or self.target_command_id is None):
			raise ValueError("Undo/redo requires target_command_id and no patch")
		return self


class EditReceipt(Document):
	protocol: Literal["axc.video.edit/1"] = "axc.video.edit/1"
	command_id: str
	project_id: str
	actor: str
	action: Literal["apply", "undo", "redo"]
	target_command_id: str | None
	base_revision: int = Field(ge=1)
	revision: int = Field(ge=2)
	patch: tuple[dict[str, JsonValue], ...]
	inverse: tuple[dict[str, JsonValue], ...]


class EditState(Document):
	protocol: Literal["axc.video.edit/1"] = "axc.video.edit/1"
	current: Revision
	undo_command_id: str | None
	redo_command_id: str | None


@runtime_checkable
class ProjectEditingPort(Protocol):
	def edit(self, command: EditCommand) -> EditReceipt: ...
	def edit_state(self, project_id: str) -> EditState: ...
	def edit_history(self, project_id: str, after_revision: int = 0, limit: int = 100) -> tuple[EditReceipt, ...]: ...


EDITING = ServiceKey[ProjectEditingPort]("video.project_editing.v1", ProjectEditingPort)


def editing_protocol() -> dict:
	return {
		"protocol": "axc.video.edit/1",
		"patch_standard": "https://www.rfc-editor.org/rfc/rfc6902",
		"pointer_standard": "https://www.rfc-editor.org/rfc/rfc6901",
		"patch_operations": ["add", "remove", "replace", "move", "copy", "test"],
		"time_unit": "seconds",
		"source_reference": "project_asset_id",
		"undo_policy": "shared_linear_history",
		"schemas": {
			"project": Project.model_json_schema(),
			"command": EditCommand.model_json_schema(),
			"receipt": EditReceipt.model_json_schema(),
			"state": EditState.model_json_schema(),
		},
	}
