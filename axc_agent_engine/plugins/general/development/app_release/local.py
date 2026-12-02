"""Explicit filesystem publisher, without pretending to provide a public URL. 显式文件系统发布器，不冒充公网托管。"""

import shutil
import tempfile
from pathlib import Path

from .contracts import Publication, Release
from .service import file_hash


class DirectoryPublisher:
	def __init__(self, root: Path):
		self.root = root.resolve()
		self.root.mkdir(parents=True, exist_ok=True)

	async def submit(self, request_id, release):
		target = self.root / request_id
		if target.exists():
			raise FileExistsError("Publication exists; query instead of resubmitting")
		with tempfile.TemporaryDirectory(dir=self.root) as temporary:
			staging = Path(temporary) / "release"
			shutil.copytree(release.directory, staging)
			(staging / "AXC-RELEASE.json").write_text(release.model_dump_json())
			staging.rename(target)
		return await self.query(request_id)

	async def query(self, request_id):
		if not request_id.isalnum():
			raise ValueError("Invalid publication ID")
		target = self.root / request_id
		record = Release.model_validate_json((target / "AXC-RELEASE.json").read_text())
		for name, expected in record.files.items():
			if file_hash(target / name) != expected:
				raise ValueError("Published files no longer match the release manifest")
		return Publication(job_id=request_id, status="ready", location=(target / record.request.entrypoint).as_uri())

	async def cancel(self, request_id):
		raise ValueError("Filesystem publication is atomic and cannot be cancelled after completion")
