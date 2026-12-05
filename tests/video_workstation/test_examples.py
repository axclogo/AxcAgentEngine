"""Execute the standalone media example and inspect its artifacts. 执行独立媒体示例并检查实际产物。"""

import hashlib
import json
from importlib import import_module
from pathlib import Path
from zipfile import ZipFile


async def test_media_example_preserves_sources_and_exports_reusable_files(media_root):
	source = media_root / "source.mp4"
	digest = hashlib.sha256(source.read_bytes()).hexdigest()
	result = await import_module("examples.16_media.run").main(media_root, "source.mp4", 0.4)
	assert result["review"]["passed"] and Path(result["media"]["path"]).stat().st_size > 0
	assert (media_root / "preview.png").read_bytes().startswith(b"\x89PNG")
	assert hashlib.sha256(source.read_bytes()).hexdigest() == digest
	assert json.loads((media_root / "result.json").read_text()) == result
	with ZipFile(result["bundle"]) as archive:
		assert {"timeline.json", "timeline.fcpxml", "manifest.json"} <= set(archive.namelist())
