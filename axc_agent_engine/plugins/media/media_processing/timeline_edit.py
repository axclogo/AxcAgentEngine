"""Pure timeline edits suitable for versioned project saves. 可用于版本化项目保存的纯时间线编辑。"""

from typing import Literal

from pydantic import Field, JsonValue

from .contracts import MediaModel, Timeline, TimelineClip


class TimelineEdit(MediaModel):
	action: Literal["add", "update", "remove", "split", "track"]
	target: str
	clip: TimelineClip | None = None
	changes: dict[str, JsonValue] = Field(default_factory=dict)
	at: float | None = Field(default=None, ge=0)
	new_id: str | None = None
	ripple: bool = False


def _ripple(clips, selected, delta, boundary):
	for clip in clips:
		if clip.id == selected.id or clip.track_id != selected.track_id:
			yield clip
		elif clip.start < boundary < clip.start + clip.duration:
			raise ValueError("Ripple boundary intersects another clip on the same track")
		elif clip.start >= boundary:
			yield clip.model_copy(update={"start": clip.start + delta})
		else:
			yield clip


def _split(clip, edit):
	if edit.at is None or not clip.start < edit.at < clip.start + clip.duration or not edit.new_id:
		raise ValueError("Split requires an interior timeline timestamp and a new clip ID")
	duration = edit.at - clip.start
	first = clip.model_copy(
		update={
			"duration": duration,
			"fade_out": 0,
			"fade_in": min(clip.fade_in, duration),
			"audio_fade_out": 0,
			"audio_fade_in": None if clip.audio_fade_in is None else min(clip.audio_fade_in, duration),
		}
	)
	second = clip.model_copy(
		update={
			"id": edit.new_id,
			"start": edit.at,
			"duration": clip.duration - duration,
			"source_start": clip.source_start + duration * clip.speed if clip.kind in ("audio", "video") else 0,
			"fade_in": 0,
			"fade_out": min(clip.fade_out, clip.duration - duration),
			"audio_fade_in": 0,
			"audio_fade_out": None
			if clip.audio_fade_out is None
			else min(clip.audio_fade_out, clip.duration - duration),
		}
	)
	return first, second


def apply_timeline_edit(timeline: Timeline, edit: TimelineEdit) -> Timeline:
	timeline = Timeline.model_validate(timeline.model_dump())
	tracks = {track.id: track for track in timeline.tracks}
	clips = list(timeline.clips)
	if edit.action == "track":
		track = tracks[edit.target]
		if "id" in edit.changes or "kind" in edit.changes:
			raise ValueError("Track identity and kind cannot change")
		tracks[edit.target] = type(track).model_validate({**track.model_dump(), **edit.changes})
	elif edit.action == "add":
		if edit.clip is None or edit.clip.id != edit.target:
			raise ValueError("Add requires the matching clip")
		if tracks[edit.clip.track_id].locked:
			raise ValueError("Track is locked")
		if edit.ripple:
			clips = list(_ripple(clips, edit.clip, edit.clip.duration, edit.clip.start))
		clips.append(edit.clip)
	else:
		selected = next((clip for clip in clips if clip.id == edit.target), None)
		if selected is None:
			raise ValueError("Unknown timeline clip")
		if tracks[selected.track_id].locked:
			raise ValueError("Track is locked")
		clips = _change_clip(clips, selected, edit, tracks)
	if not clips:
		raise ValueError("Timeline must retain at least one clip")
	duration = max(timeline.duration, max(clip.start + clip.duration for clip in clips))
	return Timeline(tracks=tuple(tracks.values()), clips=tuple(clips), duration=duration)


def _change_clip(clips, selected, edit, tracks):
	if edit.action == "remove":
		if edit.ripple:
			clips = list(_ripple(clips, selected, -selected.duration, selected.start + selected.duration))
		return [clip for clip in clips if clip.id != selected.id]
	if edit.action == "split":
		return [part for clip in clips for part in (_split(clip, edit) if clip.id == selected.id else (clip,))]
	if "id" in edit.changes or "kind" in edit.changes:
		raise ValueError("Clip identity and kind cannot change")
	updated = TimelineClip.model_validate({**selected.model_dump(), **edit.changes})
	if tracks[updated.track_id].locked:
		raise ValueError("Destination track is locked")
	if edit.ripple:
		raise ValueError("Ripple is supported by add and remove; use explicit moves for other edits")
	return [updated if clip.id == selected.id else clip for clip in clips]
