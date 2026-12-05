"""Single-operation image transforms and explicit preview generation. 单任务图像处理与显式预览生成。"""

import asyncio
import math
import multiprocessing
from pathlib import Path
from tempfile import TemporaryDirectory

from ._processor import ProcessorContext
from .contracts import Caption, CaptionFileRequest, ContactSheetRequest, ImageRequest, RenderClip, RenderSpec
from .subtitles import format_captions, parse_captions, resegment_captions


def _box(region, size):
	box = (region.x, region.y, region.x + region.width, region.y + region.height)
	if box[2] > size[0] or box[3] > size[1]:
		raise ValueError("Image region exceeds source dimensions")
	return box


def _image_files(source, request, targets):
	from PIL import Image, ImageDraw, ImageFilter, ImageOps

	with Image.open(source) as opened:
		image = ImageOps.exif_transpose(opened).convert("RGBA")
	if request.crop is not None:
		image = image.crop(_box(request.crop, image.size))
	if request.width is not None:
		image = image.resize((request.width, request.height), Image.Resampling.LANCZOS)
	if request.rotation:
		image = image.rotate(-request.rotation, expand=True)
	if request.flip_horizontal:
		image = ImageOps.mirror(image)
	if request.flip_vertical:
		image = ImageOps.flip(image)
	for mark in request.marks:
		box = _box(mark.region, image.size)
		if mark.kind == "blur":
			image.paste(image.crop(box).filter(ImageFilter.GaussianBlur(mark.width)), box)
		else:
			draw = ImageDraw.Draw(image)
			method = draw.ellipse if mark.kind == "ellipse" else draw.rectangle
			method(box, fill=mark.color if mark.kind == "mask" else None, outline=mark.color, width=mark.width)
	if image.width < request.columns or image.height < request.rows:
		raise ValueError("Image grid creates empty cells")
	for index, target in enumerate(targets):
		row, column = divmod(index, request.columns)
		cell = image.crop(
			(
				column * image.width // request.columns,
				row * image.height // request.rows,
				(column + 1) * image.width // request.columns,
				(row + 1) * image.height // request.rows,
			)
		)
		if target.suffix.lower() in (".jpg", ".jpeg"):
			cell = cell.convert("RGB")
		cell.save(target)


def _run_worker(connection, operation, args):
	try:
		operation(*args)
	except (OSError, ValueError, RuntimeError, ImportError, TypeError) as error:
		connection.send(error)
	else:
		connection.send(None)
	finally:
		connection.close()


async def _cpu(processor, operation, *args):
	if processor._closed:
		raise RuntimeError("Media processor is closed")
	context = multiprocessing.get_context("spawn")
	receiver, sender = context.Pipe(duplex=False)
	worker = context.Process(target=_run_worker, args=(sender, operation, args), daemon=True)
	try:
		worker.start()
		sender.close()
		processor._workers.add(worker)
		async with asyncio.timeout(processor._timeout):
			while not receiver.poll():
				await asyncio.sleep(0.01)
			try:
				error = receiver.recv()
			except EOFError as error:
				raise RuntimeError("Media worker exited without a result") from error
			while worker.is_alive():
				await asyncio.sleep(0.01)
		if worker.exitcode != 0:
			raise RuntimeError(f"Media worker terminated ({worker.exitcode})")
		if error is not None:
			raise error
	finally:
		if worker.pid is not None:
			if worker.is_alive():
				worker.kill()
			worker.join()
		processor._workers.discard(worker)
		worker.close()
		receiver.close()
		sender.close()


class ImageProcessing:
	async def caption_file(self: ProcessorContext, request: CaptionFileRequest):
		request = CaptionFileRequest.model_validate(request.model_dump())
		async with self._gate:
			source, target = self._path(request.path), self._path(request.output, output=True)
			if target.suffix.lower() != f".{request.output_format}":
				raise ValueError("Caption output extension must match its selected format")
			cues = parse_captions(source.read_text(encoding="utf-8-sig"), request.input_format)
			cues = tuple(
				Caption.model_validate(
					{
						**cue.model_dump(),
						"start": cue.start * request.scale + request.offset,
						"end": cue.end * request.scale + request.offset,
					}
				)
				for cue in cues
			)
			if request.max_chars is not None:
				cues = resegment_captions(cues, request.max_chars)
			with TemporaryDirectory(prefix=".captions-", dir=self.root) as temporary:
				output = Path(temporary) / target.name
				output.write_text(format_captions(cues, request.output_format), encoding="utf-8")
				return self._publish(output, target, await self._probe(output))

	async def process_image(self: ProcessorContext, request: ImageRequest):
		request = ImageRequest.model_validate(request.model_dump())
		async with self._gate:
			if self._closed:
				raise RuntimeError("Media processor is closed")
			source, output = self._path(request.path), self._path(request.output, output=True)
			if output.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp"):
				raise ValueError("Image output requires PNG, JPEG or WebP")
			count = request.rows * request.columns
			targets = (
				[output]
				if count == 1
				else [
					self._path(str(output.with_stem(f"{output.stem}-{index + 1}")), output=True)
					for index in range(count)
				]
			)
			with TemporaryDirectory(prefix=".image-", dir=self.root) as temporary:
				files = [Path(temporary) / target.name for target in targets]
				await _cpu(self, _image_files, source, request, files)
				infos = [await self._probe(path) for path in files]
				return tuple(
					self._publish(path, target, info) for path, target, info in zip(files, targets, infos, strict=True)
				)

	async def preview(self: ProcessorContext, path: str, output: str):
		info = await self.probe(path)
		if not info.has_video or info.duration <= 0:
			raise ValueError("Preview requires a timed video")
		width = min(640, info.width) // 2 * 2
		height = max(16, round(info.height * width / info.width) // 2 * 2)
		return await self.render(
			RenderSpec(
				clips=(RenderClip(path=path, duration=info.duration),),
				output=output,
				width=width,
				height=height,
				fps=24,
			)
		)

	async def contact_sheet(self: ProcessorContext, request: ContactSheetRequest):
		request = ContactSheetRequest.model_validate(request.model_dump())
		async with self._gate:
			source, target = self._path(request.path), self._path(request.output, output=True)
			if target.suffix.lower() != ".png":
				raise ValueError("Contact sheet requires PNG output")
			info = await self._probe(source)
			if not info.has_video or any(not 0 <= at < info.duration for at in request.times):
				raise ValueError("Contact sheet timestamps must lie within the video")
			with TemporaryDirectory(prefix=".sheet-", dir=self.root) as temporary:
				work = Path(temporary)
				frames = []
				for index, at in enumerate(request.times):
					frame = work / f"{index}.png"
					await self._command(
						self._args()
						+ [
							"-ss",
							str(at),
							"-i",
							str(source),
							"-frames:v",
							"1",
							"-vf",
							f"scale={request.cell_width}:-1",
							"-threads",
							"1",
							str(frame),
						]
					)
					frames.append(frame)
				output = work / "sheet.png"
				await _cpu(self, _sheet, frames, request, output)
				return self._publish(output, target, await self._probe(output))


def _sheet(frames, request, output):
	from PIL import Image, ImageDraw

	with Image.open(frames[0]) as first:
		height = first.height
	canvas = Image.new(
		"RGB", (request.columns * request.cell_width, math.ceil(len(frames) / request.columns) * (height + 20))
	)
	draw = ImageDraw.Draw(canvas)
	for index, path in enumerate(frames):
		row, column = divmod(index, request.columns)
		with Image.open(path) as frame:
			canvas.paste(frame, (column * request.cell_width, row * (height + 20)))
		draw.text((column * request.cell_width, row * (height + 20) + height), f"{request.times[index]:.3f}s")
	canvas.save(output)
