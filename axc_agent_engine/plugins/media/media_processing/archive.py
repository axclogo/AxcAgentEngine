"""Portable original-media archive with canonical edit data. 携带原素材和规范编辑数据的可迁移归档。"""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree.ElementTree import fromstring, tostring
from zipfile import ZIP_STORED, ZipFile

from ._processor import ProcessorContext
from .contracts import ExportBundleRequest, MediaInfo
from .fcpxml import _export, export_captions, export_document, interchange_notes
from .image_processing import _cpu
from .subtitles import format_captions


def _paths(spec):
	paths = {clip.path for clip in spec.clips}
	if spec.timeline is not None:
		paths.update(clip.source for clip in spec.timeline.clips if clip.source is not None)
		paths.update(clip.style.font_path for clip in spec.timeline.clips if clip.style and clip.style.font_path)
	paths.update(caption.style.font_path for caption in spec.captions if caption.style and caption.style.font_path)
	paths.update(path for path in (spec.music, spec.subtitles, spec.caption_style.font_path) if path)
	return sorted(paths)


def _relocate(value, paths):
	if isinstance(value, dict):
		return {
			name: paths[item]
			if name in ("path", "source", "music", "subtitles", "font_path") and isinstance(item, str) and item in paths
			else _relocate(item, paths)
			for name, item in value.items()
		}
	if isinstance(value, list):
		return [_relocate(item, paths) for item in value]
	return value


def _write_archive(output, contents, files):
	with ZipFile(output, "x", compression=ZIP_STORED) as archive:
		for name, content in contents.items():
			archive.writestr(name, content)
		for name, info in files.items():
			digest = hashlib.sha256()
			with Path(info.path).open("rb") as source, archive.open(name, "w", force_zip64=True) as target:
				while block := source.read(1024 * 1024):
					digest.update(block)
					target.write(block)
			if digest.hexdigest() != info.sha256:
				raise ValueError("Export source changed while packaging")


class ArchiveProcessing:
	async def export_bundle(self: ProcessorContext, request: ExportBundleRequest):
		request = ExportBundleRequest.model_validate(request.model_dump())
		async with self._gate:
			if self._closed:
				raise RuntimeError("Media processor is closed")
			target = self._path(request.output, output=True)
			if target.suffix.lower() != ".zip":
				raise ValueError("Portable export requires a .zip output")
			probe = lambda path: self._probe(self._path(path))
			contents, files = await _contents(probe, request)
			with TemporaryDirectory(prefix=".export-", dir=self.root) as temporary:
				output = Path(temporary) / "export.zip"
				await _cpu(self, _write_archive, output, contents, files)
				return self._publish(output, target, await self._probe(output))


async def _contents(probe, request):
	spec = request.spec
	paths, uris = {}, {}
	files: dict[str, MediaInfo] = {}
	for source in _paths(spec):
		info = await probe(source)
		name = f"media/{len(files):04d}{Path(info.path).suffix.lower()}"
		paths[source], uris[Path(info.path).as_uri()] = name, name
		files[name] = info
	xml = fromstring(await _export(probe, spec, request.title))
	for reference in xml.findall(".//media-rep"):
		reference.set("src", uris[reference.attrib["src"]])
	document = _relocate(spec.model_dump(mode="json"), paths)
	document["output"] = "render.mp4"
	contents = {
		"timeline.fcpxml": '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n'
		+ tostring(xml, encoding="unicode"),
		"timeline.json": json.dumps(document, ensure_ascii=False, indent=2),
		"interchange.txt": "\n".join(interchange_notes(spec)) + "\n",
		"manifest.json": json.dumps({name: info.sha256 for name, info in files.items()}, indent=2),
	}
	captions = export_captions(await export_document(probe, spec))
	if captions:
		contents["subtitles.srt"] = format_captions(captions)
	return contents, files
