"""Editable FCPXML with explicit local media references. 带明确本地素材引用的可编辑 FCPXML。"""

import math
from fractions import Fraction
from pathlib import Path
from xml.etree.ElementTree import Comment, Element, SubElement, indent, tostring

from .contracts import Caption, MediaTrack, Timeline, TimelineClip
from .subtitles import parse_captions
from .timeline_render import _document


def _time(seconds):
	value = Fraction(str(seconds)).limit_denominator(48000)
	return f"{value.numerator}/{value.denominator}s"


def _clip_element(parent, clip, resource, spec, lane):
	start = spec.frame_at(clip.start) / spec.fps
	duration = (spec.frame_at(clip.start + clip.duration) - spec.frame_at(clip.start)) / spec.fps
	element = SubElement(
		parent,
		"asset-clip",
		ref=resource,
		name=clip.id,
		lane=str(lane),
		offset=_time(start),
		start=_time(clip.source_start),
		duration=_time(duration),
		srcEnable="audio" if clip.kind == "audio" else "all",
	)
	if clip.speed != 1:
		mapping = SubElement(element, "timeMap", frameSampling="floor")
		SubElement(mapping, "timept", time="0s", value=_time(clip.source_start), interp="linear")
		SubElement(
			mapping,
			"timept",
			time=_time(duration),
			value=_time(clip.source_start + duration * clip.speed),
			interp="linear",
		)
	if clip.placement.width is not None or clip.placement.x or clip.placement.y:
		scale = (clip.placement.width or spec.width) / spec.width
		SubElement(
			element,
			"adjust-transform",
			scale=f"{scale} {(clip.placement.height or spec.height) / spec.height}",
			position=f"{100 * (clip.placement.x + ((clip.placement.width or spec.width) - spec.width) / 2) / spec.height} "
			+ f"{-100 * (clip.placement.y + ((clip.placement.height or spec.height) - spec.height) / 2) / spec.height}",
		)
	SubElement(element, "adjust-blend", amount=str(clip.placement.opacity))
	_audio_adjustments(element, clip, duration)
	return element


async def export_fcpxml(service, spec, title="Video project") -> str:
	return await _export(service.probe, spec, title)


async def _export(probe, spec, title):
	document = await export_document(probe, spec)
	root = Element("fcpxml", version="1.10")
	for note in interchange_notes(spec):
		root.append(Comment(note))
	resources = SubElement(root, "resources")
	SubElement(
		resources,
		"format",
		id="r1",
		frameDuration=_time(1 / spec.fps),
		width=str(spec.width),
		height=str(spec.height),
		colorSpace="1-1-1 (Rec. 709)",
	)
	assets: dict[str, str] = {}
	for clip in document.visible_clips:
		if clip.source is None or clip.source in assets:
			continue
		info = await probe(clip.source)
		identifier = f"r{len(assets) + 2}"
		assets[clip.source] = identifier
		asset = SubElement(
			resources,
			"asset",
			id=identifier,
			name=Path(info.path).name,
			start="0s",
			duration=_time(info.duration),
			hasVideo=str(int(info.has_video)),
			hasAudio=str(int(info.has_audio)),
		)
		SubElement(asset, "media-rep", kind="original-media", src=Path(info.path).as_uri())
	library = SubElement(root, "library")
	project = SubElement(SubElement(library, "event", name=title), "project", name=title)
	sequence = SubElement(project, "sequence", format="r1", duration=_time(spec.duration), tcStart="0s", tcFormat="NDF")
	gap = SubElement(
		SubElement(sequence, "spine"), "gap", name="Timeline", offset="0s", start="0s", duration=_time(spec.duration)
	)
	tracks = {track.id: track for track in document.tracks}
	for lane, clip in enumerate(document.visible_clips, 1):
		if clip.source is None:
			_title(resources, gap, clip, spec, lane)
		else:
			if tracks[clip.track_id].muted:
				clip = clip.model_copy(update={"volume": 0})
			_clip_element(gap, clip, assets[clip.source], spec, -lane if clip.kind == "audio" else lane)
	indent(root)
	return '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n' + tostring(root, encoding="unicode")


def _title(resources, parent, clip, spec, lane):
	identifier = f"title{lane}"
	SubElement(
		resources,
		"effect",
		id=identifier,
		name="Basic Title",
		uid=".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti",
	)
	element = SubElement(
		parent,
		"title",
		ref=identifier,
		name=clip.id,
		lane=str(lane),
		offset=_time(spec.frame_at(clip.start) / spec.fps),
		start="0s",
		duration=_time((spec.frame_at(clip.start + clip.duration) - spec.frame_at(clip.start)) / spec.fps),
	)
	text = SubElement(element, "text")
	SubElement(text, "text-style", ref=f"style{lane}").text = clip.text
	style = SubElement(element, "text-style-def", id=f"style{lane}")
	SubElement(
		style,
		"text-style",
		font="Arial",
		fontSize=str((clip.style or spec.caption_style).font_size),
		fontColor="1 1 1 1",
		alignment="center",
	)


async def export_document(probe, spec):
	document = _document(spec)
	tracks, clips = list(document.tracks), list(document.clips)
	prefix = "export"
	while any(track.id.startswith(prefix) for track in tracks) or any(clip.id.startswith(prefix) for clip in clips):
		prefix += "_"
	if spec.music:
		info = await probe(spec.music)
		if not info.has_audio or info.duration <= 0:
			raise ValueError("Background music requires a timed audio stream")
		track_id = prefix + "_music"
		tracks.append(MediaTrack(id=track_id, kind="audio"))
		start = 0.0
		while start < spec.duration - 1e-8:
			duration = min(info.duration, spec.duration - start)
			clips.append(
				TimelineClip(
					id=f"{prefix}_{len(clips)}",
					track_id=track_id,
					kind="audio",
					source=info.path,
					start=start,
					duration=duration,
					volume=spec.music_volume,
				)
			)
			start += duration
	captions = list(spec.captions)
	if spec.subtitles:
		info = await probe(spec.subtitles)
		path = Path(info.path)
		captions.extend(parse_captions(path.read_text(encoding="utf-8-sig"), path.suffix[1:].lower()))
	if captions:
		if any(caption.end > spec.duration + 0.001 for caption in captions):
			raise ValueError("Caption extends beyond rendered duration")
		track_id = prefix + "_captions"
		tracks.append(MediaTrack(id=track_id, kind="subtitle", order=max(track.order for track in tracks) + 1))
		for caption in captions:
			clips.append(
				TimelineClip(
					id=f"{prefix}_{len(clips)}",
					track_id=track_id,
					kind="subtitle",
					start=caption.start,
					duration=caption.end - caption.start,
					text=caption.text,
					style=caption.style,
				)
			)
	return Timeline(tracks=tuple(tracks), clips=tuple(clips), duration=max(document.duration, spec.duration))


def export_captions(document):
	return tuple(
		Caption(start=clip.start, end=clip.start + clip.duration, text=clip.text, style=clip.style)
		for clip in document.visible_clips
		if clip.kind == "subtitle"
	)


def interchange_notes(spec):
	notes = ["FCPXML is an editable interchange view; timeline.json is the complete render contract."]
	document = _document(spec)
	if any(clip.crop is not None for clip in document.clips):
		notes.append("Source crop rectangles remain in timeline.json; reapply them in the external editor.")
	if spec.captions or spec.subtitles or any(clip.kind in ("text", "subtitle") for clip in document.clips):
		notes.append(
			"FCPXML uses basic titles; font files, backgrounds, highlights and animation remain in timeline.json."
		)
	if any(clip.fade_in or clip.fade_out for clip in document.clips):
		notes.append("Visual fades remain in timeline.json; FCPXML includes audio volume ramps.")
	return tuple(notes)


def _audio_adjustments(element, clip, duration):
	volume = SubElement(element, "adjust-volume", amount=f"{20 * math.log10(clip.volume) if clip.volume else -96}dB")
	fade_in = clip.fade_in if clip.audio_fade_in is None else clip.audio_fade_in
	fade_out = clip.fade_out if clip.audio_fade_out is None else clip.audio_fade_out
	if fade_in or fade_out:
		param = SubElement(volume, "param", name="amount")
		animation = SubElement(param, "keyframeAnimation")
		for time, value in (
			(0, 0 if fade_in else clip.volume),
			(fade_in, clip.volume),
			(duration - fade_out, clip.volume),
			(duration, 0 if fade_out else clip.volume),
		):
			SubElement(
				animation,
				"keyframe",
				time=_time(clip.source_start + time),
				value=f"{20 * math.log10(value) if value else -96}dB",
				interp="linear",
			)
