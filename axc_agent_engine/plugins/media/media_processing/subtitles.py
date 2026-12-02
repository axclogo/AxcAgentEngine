"""Explicit timed-caption import, segmentation and export. 显式时间字幕导入、分段与导出。"""

import json
import re

from .contracts import Caption


def _seconds(value: str) -> float:
	match = re.fullmatch(r"(?:(\d+):)?([0-5]\d):([0-5]\d)[,.](\d{3})", value.strip())
	if match is None:
		raise ValueError(f"Invalid subtitle timestamp: {value}")
	hours, minutes, seconds, millis = match.groups()
	return int(hours or 0) * 3600 + int(minutes) * 60 + int(seconds) + int(millis) / 1000


def parse_captions(content: str, format: str = "srt") -> tuple[Caption, ...]:
	if format == "json":
		payload = json.loads(content)
		result = tuple(Caption.model_validate(item) for item in payload["segments"])
		if not result:
			raise ValueError("Subtitle input contains no cues")
		return result
	if format not in ("srt", "vtt"):
		raise ValueError("Caption format must be srt, vtt or json segments")
	blocks = re.split(r"\n\s*\n", content.lstrip("\ufeff").replace("\r\n", "\n").strip())
	result = []
	for block in blocks:
		lines = block.splitlines()
		if not lines:
			raise ValueError("Subtitle input contains no cues")
		if format == "vtt" and lines[0] == "WEBVTT":
			continue
		if "-->" not in lines[0]:
			lines = lines[1:]
		if not lines or "-->" not in lines[0] or len(lines) < 2:
			raise ValueError("Subtitle block requires timestamps and text")
		start, end = lines[0].split("-->")
		result.append(Caption(start=_seconds(start), end=_seconds(end), text="\n".join(lines[1:])))
	if not result:
		raise ValueError("Subtitle input contains no cues")
	return tuple(result)


def timestamp(seconds: float, separator: str = ",") -> str:
	millis = round(seconds * 1000)
	hours, millis = divmod(millis, 3600000)
	minutes, millis = divmod(millis, 60000)
	seconds, millis = divmod(millis, 1000)
	return f"{hours:02}:{minutes:02}:{seconds:02}{separator}{millis:03}"


def format_captions(captions: tuple[Caption, ...], format: str = "srt") -> str:
	if format == "json":
		return json.dumps({"segments": [caption.model_dump(mode="json") for caption in captions]}, ensure_ascii=False)
	if format not in ("srt", "vtt"):
		raise ValueError("Caption format must be srt, vtt or json segments")
	separator = "." if format == "vtt" else ","
	blocks = [
		f"{index}\n{timestamp(caption.start, separator)} --> {timestamp(caption.end, separator)}\n{caption.text}"
		for index, caption in enumerate(captions, 1)
	]
	return ("WEBVTT\n\n" if format == "vtt" else "") + "\n\n".join(blocks) + "\n"


def resegment_captions(captions: tuple[Caption, ...], max_chars: int) -> tuple[Caption, ...]:
	if type(max_chars) is not int or max_chars < 1:
		raise ValueError("max_chars must be positive")
	result = []
	for caption in captions:
		for offset in range(0, len(caption.text), max_chars):
			end = min(offset + max_chars, len(caption.text))
			duration = caption.end - caption.start
			result.append(
				caption.model_copy(
					update={
						"start": caption.start + duration * offset / len(caption.text),
						"end": caption.start + duration * end / len(caption.text),
						"text": caption.text[offset:end],
					}
				)
			)
	return tuple(result)
