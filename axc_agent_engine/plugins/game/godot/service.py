"""Explicit Godot CLI integration using the shared runtime. 通过通用运行服务显式接入 Godot 命令行。"""

import hashlib
import json
import re
from pathlib import Path
from uuid import uuid4

from axc_agent_engine.plugins.general.development.app_runtime.contracts import CommandRequest, LaunchSpec

from .contracts import GodotEvidence


def source_hashes(root):
	result = {}
	for file in sorted(root.rglob("*")):
		relative = file.relative_to(root)
		if any(part in {".godot", ".git"} for part in relative.parts) or not file.is_file():
			continue
		if not file.resolve().is_relative_to(root):
			raise ValueError(f"Project symlink escapes source root: {relative}")
		with file.open("rb") as stream:
			result[relative.as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
	return result


class GodotService:
	def __init__(self, runtime, executable: str, evidence_root: Path):
		self.runtime = runtime
		self.executable = str(Path(executable).resolve(strict=True))
		self.root = evidence_root.resolve()
		self.root.mkdir(parents=True, exist_ok=True)
		self._version: str | None = None

	def _project(self, directory):
		root = Path(directory).resolve(strict=True)
		if not (root / "project.godot").is_file():
			raise FileNotFoundError(root / "project.godot")
		if self.root.is_relative_to(root):
			raise ValueError("Evidence directory must be outside project source")
		return root

	async def _command(self, directory, args, *, timeout=60):
		result = await self.runtime.command(
			CommandRequest(argv=(self.executable, *args), cwd=str(directory), timeout=timeout)
		)
		text = result.stdout + "\n" + result.stderr
		for path in (result.stdout_path, result.stderr_path):
			if path:
				text += Path(path).read_text(errors="replace")
		if re.search(r"(?m)^(?:SCRIPT ERROR|ERROR):", text):
			raise RuntimeError(f"Godot reported an error even though its process exited successfully: {text[-12000:]}")
		return result

	async def _check_version(self):
		if self._version is None:
			result = await self._command(self.root, ("--version",))
			version: str = result.stdout.strip()
			self._version = version
			match = re.match(r"4\.(\d+)\.", version)
			if match is None or int(match[1]) < 5:
				self._version = None
				raise ValueError("This adapter requires Godot 4.5 or newer within major version 4")
		return self._version

	def _args(self, directory):
		return ("--headless", "--path", str(directory), "--max-fps", "30", "--single-threaded-scene")

	async def inspect(self, directory):
		root = self._project(directory)
		version = await self._check_version()
		output = self.root / f"inspect-{uuid4().hex}.json"
		script = Path(__file__).with_name("inspect.gd")
		await self._command(root, (*self._args(root), "--script", str(script), "--", str(output)))
		return {**json.loads(output.read_text()), "engine_version": version, "directory": str(root)}

	async def import_project(self, directory):
		root = self._project(directory)
		await self._check_version()
		result = await self._command(root, (*self._args(root), "--import"), timeout=120)
		return {
			"imported": True,
			"stdout": result.stdout,
			"stderr": result.stderr,
			"stdout_path": result.stdout_path,
			"stderr_path": result.stderr_path,
		}

	async def run(self, request):
		root = self._project(request.directory)
		await self._check_version()
		args = self._args(root)
		if not request.headless:
			args = args[1:]
		if request.scene:
			self._scene(root, request.scene)
			args += (request.scene,)
		return await self.runtime.start(
			LaunchSpec(argv=(self.executable, *args), cwd=str(root), lifetime=request.lifetime, label="godot")
		)

	def _scene(self, root, scene):
		path = (root / scene.removeprefix("res://")).resolve(strict=True)
		if not path.is_relative_to(root) or path.suffix != ".tscn":
			raise ValueError("Expected a .tscn scene inside the Godot project")

	async def export(self, request):
		root = self._project(request.directory)
		version = await self._check_version()
		output = Path(request.output).resolve()
		if output.parent.exists():
			raise FileExistsError("Export requires a new directory so sidecar files cannot overwrite older builds")
		if output.is_relative_to(root) or not (root / "export_presets.cfg").is_file():
			raise ValueError("Export outside source root and supply export_presets.cfg")
		output.parent.mkdir(parents=True)
		args = (*self._args(root), f"--export-{request.mode}", request.preset, str(output))
		result = await self._command(root, args, timeout=request.timeout)
		if not output.is_file() or not output.stat().st_size:
			raise FileNotFoundError(f"Godot did not produce the requested export: {output}")
		return {
			"output": str(output),
			"engine_version": version,
			"files": source_hashes(output.parent),
			"stdout": result.stdout,
			"stderr": result.stderr,
			"stdout_path": result.stdout_path,
			"stderr_path": result.stderr_path,
		}

	async def test(self, request):
		root = self._project(request.directory)
		version = await self._check_version()
		if request.scene:
			self._scene(root, request.scene)
		if request.headless and any(step.kind == "snapshot" for step in request.steps):
			raise ValueError("Godot headless cannot render screenshots; request a rendered test")
		identifier = uuid4().hex
		folder = self.root / identifier
		folder.mkdir()
		plan = folder / "plan.json"
		plan.write_text(request.model_dump_json())
		before = source_hashes(root)
		args = self._args(root)
		if not request.headless:
			args = (*args[1:], "--rendering-method", "gl_compatibility", "--resolution", "640x360")
		script = Path(__file__).with_name("playtest.gd")
		result = await self._command(root, (*args, "--script", str(script), "--", str(folder)), timeout=request.timeout)
		if source_hashes(root) != before:
			raise RuntimeError("Project source changed during the playtest; evidence cannot attest this revision")
		report = json.loads((folder / "result.json").read_text())
		evidence = GodotEvidence(
			id=identifier,
			engine_version=version,
			request=request,
			passed=bool(report["checks"]) and all(item["passed"] for item in report["checks"]),
			checks=tuple(report["checks"]),
			snapshots=tuple(report["snapshots"]),
			snapshot_hashes=self._snapshots(folder, report["snapshots"]),
			file_hashes=before,
			report_path=str(folder / "evidence.json"),
			stdout=result.stdout,
			stderr=result.stderr,
			stdout_path=result.stdout_path,
			stderr_path=result.stderr_path,
		)
		Path(evidence.report_path).write_text(evidence.model_dump_json())
		return evidence

	def evidence(self, test_id):
		if not test_id.isalnum():
			raise ValueError("Invalid test ID")
		folder = self.root / test_id
		record = GodotEvidence.model_validate_json((folder / "evidence.json").read_text())
		if self._snapshots(folder, record.snapshots) != record.snapshot_hashes:
			raise ValueError("Godot screenshot evidence has changed")
		return record

	def _snapshots(self, folder, paths):
		hashes = {}
		for name in paths:
			path = Path(name).resolve(strict=True)
			if path.parent != folder or path.suffix != ".png":
				raise ValueError("Godot screenshot must be a PNG owned by this test")
			with path.open("rb") as stream:
				hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
		return hashes
