"""Bounded multitrack compositing with normalized inputs. 通过规范化输入进行资源受限的多轨合成。"""

from .caption_images import caption_image
from .contracts import Caption, MediaTrack, RenderClip, Timeline, TimelineClip
from .image_processing import _cpu
from .subtitles import format_captions, parse_captions


def _document(spec):
	if spec.timeline is not None:
		return spec.timeline
	position, clips = 0.0, []
	for index, (source, duration) in enumerate(zip(spec.clips, spec.frame_durations, strict=True)):
		clips.append(
			TimelineClip(
				id=str(index),
				track_id="main",
				kind="image" if source.image else "video",
				source=source.path,
				start=position,
				duration=duration,
				source_start=source.start,
				volume=source.audio_volume,
				speed=source.speed,
				crop=source.crop,
				audio_fade_in=source.audio_fade_in,
				audio_fade_out=source.audio_fade_out,
			)
		)
		position += duration
	tracks = tuple(MediaTrack(id=kind, kind=kind) for kind in ("video", "image"))
	layers = tuple(clip.model_copy(update={"track_id": clip.kind}) for clip in clips)
	return Timeline(tracks=tracks, clips=layers, duration=spec.duration)


async def _normalize(processor, clip, spec, work):
	duration = (spec.frame_at(clip.start + clip.duration) - spec.frame_at(clip.start)) / spec.fps
	info = await processor._probe(processor._path(clip.source))
	if clip.kind == "image":
		output = work / f"layer-{len(list(work.iterdir()))}.png"
		await _cpu(processor, _still_layer, info.path, clip, spec, output)
		return output
	source = _render_clip(clip)
	if clip.kind == "audio":
		if not info.has_audio or clip.source_start + clip.duration * clip.speed > info.duration + 0.05:
			raise ValueError("Audio clip has no stream or exceeds its source")
		output = work / f"layer-{len(list(work.iterdir()))}.wav"
		await processor._command(
			processor._args()
			+ [
				"-ss",
				str(clip.source_start),
				"-i",
				info.path,
				"-vn",
				"-af",
				processor._audio_filter(source, duration),
				"-t",
				str(duration),
				"-c:a",
				"pcm_s16le",
				"-ar",
				"48000",
				"-ac",
				"2",
				"-threads",
				"1",
				str(output),
			]
		)
	else:
		output = work / f"layer-{len(list(work.iterdir()))}.mov"
		local = spec.model_copy(
			update={"width": clip.placement.width or spec.width, "height": clip.placement.height or spec.height}
		)
		await processor._segment(source, local, output, duration)
	return output


def _still_layer(path, clip, spec, output):
	from PIL import Image, ImageOps

	from .image_processing import _box

	with Image.open(path) as source:
		image = ImageOps.exif_transpose(source).convert("RGBA")
	if clip.crop is not None:
		image = image.crop(_box(clip.crop, image.size))
	size = (clip.placement.width or spec.width, clip.placement.height or spec.height)
	image = ImageOps.contain(image, size, Image.Resampling.LANCZOS)
	canvas = Image.new("RGBA", size)
	canvas.paste(image, ((size[0] - image.width) // 2, (size[1] - image.height) // 2))
	canvas.save(output)


def _visual_filter(clip, index, spec):
	start = spec.frame_at(clip.start) / spec.fps
	filters = ["format=rgba", f"colorchannelmixer=aa={clip.placement.opacity}"]
	if clip.fade_in:
		filters.append(f"fade=t=in:st=0:d={clip.fade_in}:alpha=1")
	if clip.fade_out:
		filters.append(f"fade=t=out:st={clip.duration - clip.fade_out}:d={clip.fade_out}:alpha=1")
	filters.append(f"setpts=PTS-STARTPTS+{start}/TB")
	return f"[{index}:v]{','.join(filters)}[v{index}]"


async def _composite(processor, layers, spec, work):
	duration = spec.duration
	args = processor._args() + [
		"-f",
		"lavfi",
		"-i",
		f"color=c=black:s={spec.width}x{spec.height}:r={spec.fps}:d={duration}",
		"-f",
		"lavfi",
		"-i",
		f"anullsrc=r=48000:cl=stereo:d={duration}",
	]
	filters, visual, audio = [], "0:v", ["1:a"]
	for index, (clip, path) in enumerate(layers, 2):
		args += ["-threads", "1"]
		if path.suffix == ".png":
			args += ["-loop", "1", "-framerate", str(spec.fps), "-t", str(clip.duration)]
		args += ["-i", str(path)]
		start = spec.frame_at(clip.start) / spec.fps
		end = spec.frame_at(clip.start + clip.duration) / spec.fps
		if clip.kind != "audio":
			filters.append(_visual_filter(clip, index, spec))
			filters.append(
				f"[{visual}][v{index}]overlay=x={clip.placement.x}:y={clip.placement.y}:"
				f"eof_action=pass:repeatlast=0:enable='gte(t,{start})*lt(t,{end})'[o{index}]"
			)
			visual = f"o{index}"
		if path.suffix in (".mov", ".wav"):
			filters.append(f"[{index}:a]adelay={round(start * 48000)}S:all=1[a{index}]")
			audio.append(f"a{index}")
	filters.append("".join(f"[{label}]" for label in audio) + f"amix=inputs={len(audio)}:normalize=0[a]")
	output = work / "composite.mov"
	args += _composition_output(filters, visual, spec, output)
	await processor._command(args)
	await processor._validate_segment(output, duration, spec.fps)
	return output


async def _caption_layer(processor, caption, spec, work, original=None):
	path = work / f"caption-{len(list(work.iterdir()))}.png"
	local = (
		spec
		if original is None
		else spec.model_copy(
			update={"width": original.placement.width or spec.width, "height": original.placement.height or spec.height}
		)
	)
	style = caption.style or spec.caption_style
	if style.font_path is None:
		raise ValueError("Burned captions require an explicit workspace font_path")
	await _cpu(processor, caption_image, processor._path(style.font_path), caption, local, path)
	duration = caption.end - caption.start
	clip = TimelineClip(
		id=path.stem,
		track_id="captions",
		kind="text",
		text=caption.text,
		start=caption.start,
		duration=duration,
		fade_in=min(0.15, duration) if style.animation == "fade" else 0,
	)
	return (original or clip), path


async def render_timeline(processor, spec, work):
	document = _document(spec)
	tracks = {track.id: track for track in document.tracks}
	layers, captions = [], list(spec.captions)
	if spec.subtitles is not None:
		path = processor._path(spec.subtitles)
		captions.extend(parse_captions(path.read_text(encoding="utf-8-sig"), path.suffix.lower().lstrip(".")))
	for clip in document.visible_clips:
		if clip.kind in ("text", "subtitle"):
			caption = Caption(start=clip.start, end=clip.start + clip.duration, text=clip.text, style=clip.style)
			if clip.kind == "subtitle":
				captions.append(caption)
			else:
				layers.append(await _caption_layer(processor, caption, spec, work, clip))
		else:
			if tracks[clip.track_id].muted:
				clip = clip.model_copy(update={"volume": 0})
			layers.append((clip, await _normalize(processor, clip, spec, work)))
	if spec.subtitle_mode == "burn":
		for caption in captions:
			layers.append(await _caption_layer(processor, caption, spec, work))
	elif any(caption.style is not None for caption in captions):
		raise ValueError("Styled captions require burn mode; soft subtitles cannot preserve styling")
	joined = await _composite(processor, layers, spec, work)
	subtitles = None
	if captions and spec.subtitle_mode == "soft":
		subtitles = str(work / "captions.srt")
		(work / "captions.srt").write_text(format_captions(tuple(captions)), encoding="utf-8")
	return await processor._finish(joined, spec.model_copy(update={"subtitles": subtitles}), work)


def _composition_output(filters, visual, spec, output):
	return [
		"-filter_complex",
		";".join(filters),
		"-map",
		f"[{visual}]" if filters and visual != "0:v" else visual,
		"-map",
		"[a]",
		"-t",
		str(spec.duration),
		"-c:v",
		"libx264",
		"-threads",
		"1",
		"-preset",
		"veryfast",
		"-pix_fmt",
		"yuv420p",
		"-c:a",
		"pcm_s16le",
		str(output),
	]


def _render_clip(clip):
	return RenderClip(
		path=clip.source,
		start=clip.source_start,
		duration=clip.duration,
		image=clip.kind == "image",
		speed=clip.speed,
		audio_volume=clip.volume,
		crop=clip.crop,
		audio_fade_in=clip.fade_in if clip.audio_fade_in is None else clip.audio_fade_in,
		audio_fade_out=clip.fade_out if clip.audio_fade_out is None else clip.audio_fade_out,
	)
