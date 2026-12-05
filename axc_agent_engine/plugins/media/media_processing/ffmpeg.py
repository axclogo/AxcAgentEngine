"""Single-process, single-thread FFmpeg with explicit filesystem roots. 显式目录隔离的单进程单线程 FFmpeg。"""

import asyncio
import hashlib
import json
import math
import os
import shutil
from multiprocessing.process import BaseProcess
from pathlib import Path
from tempfile import TemporaryDirectory

from .archive import ArchiveProcessing
from .contracts import MediaInfo, RenderSpec
from .image_processing import ImageProcessing
from .timeline_render import render_timeline


class FFmpegProcessor(ImageProcessing, ArchiveProcessing):
	def __init__(self, root: Path, *, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", timeout: float = 300):
		self.root = root.resolve(strict=True)
		if not self.root.is_dir() or timeout <= 0:
			raise ValueError("An existing workspace directory and positive timeout are required")
		ffmpeg_path, ffprobe_path = shutil.which(ffmpeg), shutil.which(ffprobe)
		if ffmpeg_path is None or ffprobe_path is None:
			raise FileNotFoundError("FFmpeg and ffprobe must be installed explicitly by the host")
		self._ffmpeg, self._ffprobe = ffmpeg_path, ffprobe_path
		self._timeout, self._gate = timeout, asyncio.Semaphore(1)
		self._processes: set[asyncio.subprocess.Process] = set()
		self._workers: set[BaseProcess] = set()
		self._closed = False

	def _path(self, value: str, *, output: bool = False) -> Path:
		path = Path(value)
		path = (self.root / path).resolve() if not path.is_absolute() else path.resolve()
		if not path.is_relative_to(self.root):
			raise ValueError("Media path is outside the host workspace")
		if output:
			if path.exists():
				raise FileExistsError(path)
			if not path.parent.is_dir():
				raise FileNotFoundError(path.parent)
		elif not path.is_file():
			raise FileNotFoundError(path)
		return path

	async def _command(self, arguments: list[str]) -> bytes:
		if self._closed:
			raise RuntimeError("Media processor is closed")
		launch = asyncio.create_task(
			asyncio.create_subprocess_exec(*arguments, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
		)
		process = None
		try:
			process = await asyncio.shield(launch)
			self._processes.add(process)
			if self._closed:
				raise RuntimeError("Media processor is closed")
			async with asyncio.timeout(self._timeout):
				stdout, stderr = await process.communicate()
			if process.returncode:
				raise RuntimeError(f"Media command failed ({process.returncode}): {stderr.decode(errors='replace')}")
			return stdout
		finally:
			if process is None:
				process = await launch
			if process.returncode is None:
				process.kill()
			await process.wait()
			self._processes.discard(process)

	def _args(self) -> list[str]:
		return [
			self._ffmpeg,
			"-nostdin",
			"-hide_banner",
			"-loglevel",
			"error",
			"-n",
			"-threads",
			"1",
			"-filter_threads",
			"1",
			"-filter_complex_threads",
			"1",
		]

	async def _metadata(self, path: Path):
		return json.loads(
			await self._command(
				[
					self._ffprobe,
					"-v",
					"error",
					"-threads",
					"1",
					"-show_format",
					"-show_streams",
					"-of",
					"json",
					str(path),
				]
			)
		)

	async def _probe(self, path: Path) -> MediaInfo:
		if self._closed:
			raise RuntimeError("Media processor is closed")
		data = (
			{"streams": []}
			if path.suffix.lower()
			in (".ttf", ".otf", ".ttc", ".txt", ".md", ".json", ".npy", ".glb", ".gltf", ".obj", ".ply", ".zip")
			else await self._metadata(path)
		)
		streams = data["streams"]
		video = next((item for item in streams if item["codec_type"] == "video"), None)
		width, height = (video["width"], video["height"]) if video else (0, 0)
		rotation = (
			next((item["rotation"] for item in video.get("side_data_list", []) if "rotation" in item), 0)
			if video
			else 0
		)
		if abs(rotation) % 180 == 90:
			width, height = height, width
		duration = float(data.get("format", {}).get("duration", 0))
		digest = await self._digest(path)
		return MediaInfo(
			path=str(path),
			sha256=digest,
			duration=duration,
			width=width,
			height=height,
			has_video=video is not None,
			has_audio=any(item["codec_type"] == "audio" for item in streams),
		)

	async def probe(self, path: str) -> MediaInfo:
		async with self._gate:
			return await self._probe(self._path(path))

	async def _digest(self, path: Path) -> str:
		digest = hashlib.sha256()
		with path.open("rb") as source:
			while block := source.read(1024 * 1024):
				if self._closed:
					raise RuntimeError("Media processor is closed")
				digest.update(block)
				await asyncio.sleep(0)
		return digest.hexdigest()

	def _publish(self, source: Path, target: Path, info: MediaInfo) -> MediaInfo:
		with source.open("rb") as stream:
			os.fsync(stream.fileno())
		os.link(source, target)
		directory = os.open(target.parent, os.O_RDONLY)
		try:
			os.fsync(directory)
		finally:
			os.close(directory)
		return info.model_copy(update={"path": str(target)})

	async def render(self, spec: RenderSpec) -> MediaInfo:
		spec = RenderSpec.model_validate(spec.model_dump())
		async with self._gate:
			output = self._path(spec.output, output=True)
			if output.suffix.lower() != ".mp4":
				raise ValueError("Render output must use .mp4")
			await self._validate_subtitles(spec)
			with TemporaryDirectory(prefix=".render-", dir=self.root) as temporary:
				work = Path(temporary)
				if spec.timeline is not None or spec.captions or spec.subtitle_mode == "burn":
					finished = await render_timeline(self, spec, work)
					return self._publish(finished, output, await self._probe(finished))
				for index, (clip, duration) in enumerate(zip(spec.clips, spec.frame_durations, strict=True)):
					await self._segment(clip, spec, work / f"{index}.mov", duration)
				manifest = work / "concat.txt"
				manifest.write_text("".join(f"file '{index}.mov'\n" for index in range(len(spec.clips))))
				joined = work / "joined.mov"
				await self._command(
					self._args()
					+ [
						"-f",
						"concat",
						"-safe",
						"1",
						"-i",
						str(manifest),
						"-c",
						"copy",
						"-movflags",
						"+faststart",
						str(joined),
					]
				)
				finished = await self._finish(joined, spec, work)
				info = await self._probe(finished)
				return self._publish(finished, output, info)

	async def _segment(self, clip, spec, output, duration):
		path = self._path(clip.path)
		info = await self._probe(path)
		if not info.has_video or (not clip.image and clip.start + clip.duration * clip.speed > info.duration + 0.05):
			raise ValueError(f"Clip has no video or extends beyond source: {path}")
		if clip.image and (clip.start or clip.speed != 1):
			raise ValueError("Still images cannot have a trim start")
		args = self._args()
		args += ["-loop", "1"] if clip.image else ["-ss", str(clip.start)]
		args += ["-i", str(path)]
		use_audio = info.has_audio and clip.audio_volume > 0
		if not use_audio:
			args += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
		vf = self._video_filter(clip, spec, info)
		args += [
			"-map",
			"0:v:0",
			"-map",
			"0:a:0" if use_audio else "1:a:0",
			"-vf",
			vf,
			"-af",
			self._audio_filter(clip, duration),
			"-t",
			str(duration),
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
			"-ar",
			"48000",
			"-ac",
			"2",
			str(output),
		]
		await self._command(args)
		await self._validate_segment(output, duration, spec.fps)

	def _audio_filter(self, clip, duration):
		filters = [
			"aresample=48000:async=1:first_pts=0",
			f"atempo={clip.speed**0.5}",
			f"atempo={clip.speed**0.5}",
			"apad",
			f"atrim=duration={duration}",
			"asetpts=PTS-STARTPTS",
			f"volume={clip.audio_volume}",
		]
		if clip.audio_fade_in:
			filters.append(f"afade=t=in:d={clip.audio_fade_in}")
		if clip.audio_fade_out:
			filters.append(f"afade=t=out:st={max(0, duration - clip.audio_fade_out)}:d={clip.audio_fade_out}")
		return ",".join(filters)

	async def _validate_segment(self, path, duration, fps):
		streams = (await self._metadata(path))["streams"]
		video = next((item for item in streams if item["codec_type"] == "video"), None)
		audio = next((item for item in streams if item["codec_type"] == "audio"), None)
		if video is None or int(video["nb_frames"]) != round(duration * fps):
			raise ValueError("Clip cannot supply the planned video frames")
		if audio is None or abs(float(audio["duration"]) - duration) > 1 / 48000:
			raise ValueError("Clip audio does not cover the planned timeline")

	def _video_filter(self, clip, spec, info):
		filters = [f"setpts=(PTS-STARTPTS)/{clip.speed}"]
		if clip.crop is not None:
			crop = clip.crop
			if crop.x + crop.width > info.width or crop.y + crop.height > info.height:
				raise ValueError("Crop region extends beyond the source frame")
			filters.append(f"crop={crop.width}:{crop.height}:{crop.x}:{crop.y}:exact=1")
		filters.extend(
			(
				f"scale={spec.width}:{spec.height}:force_original_aspect_ratio=decrease",
				f"pad={spec.width}:{spec.height}:(ow-iw)/2:(oh-ih)/2",
				"setsar=1",
				f"fps={spec.fps}",
				f"tpad=stop_mode=clone:stop_duration={1 / spec.fps}",
			)
		)
		return ",".join(filters)

	async def _finish(self, joined, spec, work):
		args = self._args() + ["-i", str(joined)]
		if spec.music is not None:
			args += ["-stream_loop", "-1", "-i", str(self._path(spec.music))]
		if spec.subtitles is not None:
			args += ["-i", str(self._path(spec.subtitles))]
		args += ["-map", "0:v:0", "-c:v", "copy"]
		if spec.music is not None:
			graph = f"[1:a]volume={spec.music_volume}[bg];[0:a][bg]amix=inputs=2:duration=first:normalize=0[a]"
			args += ["-filter_complex", graph, "-map", "[a]", "-c:a", "aac"]
		else:
			args += ["-map", "0:a:0", "-c:a", "aac"]
		if spec.subtitles is not None:
			args += ["-map", "2:s:0" if spec.music is not None else "1:s:0", "-c:s", "mov_text"]
		output = work / "finished.mp4"
		args += ["-t", str(spec.duration), "-threads", "1", "-movflags", "+faststart", str(output)]
		await self._command(args)
		return output

	async def _validate_subtitles(self, spec):
		if spec.subtitles is None:
			return
		data = json.loads(
			await self._command(
				[
					self._ffprobe,
					"-v",
					"error",
					"-threads",
					"1",
					"-select_streams",
					"s:0",
					"-show_packets",
					"-show_entries",
					"packet=pts_time,duration_time",
					"-of",
					"json",
					str(self._path(spec.subtitles)),
				]
			)
		)
		packets = data.get("packets", [])
		if not packets:
			raise ValueError("Subtitle input contains no timed cues")
		end = spec.duration
		for packet in packets:
			if "pts_time" not in packet or "duration_time" not in packet:
				raise ValueError("Subtitle cue requires explicit start and duration")
			start, duration = float(packet["pts_time"]), float(packet["duration_time"])
			if not all(math.isfinite(value) for value in (start, duration)):
				raise ValueError("Subtitle cue times must be finite")
			if start < 0 or duration <= 0 or start + duration > end + 0.001:
				raise ValueError("Subtitle cue extends beyond the rendered timeline")

	async def _extract(self, path, output, options):
		async with self._gate:
			source, target = self._path(path), self._path(output, output=True)
			with TemporaryDirectory(prefix=".extract-", dir=self.root) as temporary:
				result = Path(temporary) / target.name
				await self._command(self._args() + ["-i", str(source), *options, "-threads", "1", str(result)])
				info = await self._probe(result)
				return self._publish(result, target, info)

	async def thumbnail(self, path: str, output: str, at: float = 0) -> MediaInfo:
		if not isinstance(at, (int, float)) or not 0 <= at < float("inf") or Path(output).suffix != ".png":
			raise ValueError("Thumbnail requires a finite nonnegative timestamp and .png output")
		return await self._extract(path, output, ["-ss", str(at), "-frames:v", "1", "-update", "1"])

	async def extract_audio(self, path: str, output: str) -> MediaInfo:
		if Path(output).suffix != ".wav":
			raise ValueError("Audio extraction requires .wav output")
		return await self._extract(path, output, ["-vn", "-c:a", "pcm_s16le"])

	async def close(self) -> None:
		self._closed = True
		for worker in tuple(self._workers):
			if worker.is_alive():
				worker.kill()
		for process in tuple(self._processes):
			if process.returncode is None:
				process.kill()
			await process.wait()
		async with self._gate:
			pass
