"""Public file deltas produced by engine tools. 引擎工具产生的公开文件差异。"""

import hashlib
from dataclasses import asdict, dataclass
from difflib import unified_diff
from typing import Literal


@dataclass(frozen=True)
class FileChange:
	path: str
	operation: Literal["create", "modify", "append"]
	before_sha256: str | None
	after_sha256: str
	diff: str
	added: int
	removed: int
	truncated: bool
	binary: bool

	def to_dict(self) -> dict:
		return asdict(self)


def file_change(path: str, before: bytes | None, after: bytes, options: dict) -> FileChange:
	limit = options["diff_max_bytes"]
	if type(limit) is not int or limit < 1:
		raise ValueError("diff_max_bytes must be a positive integer")
	binary = b"\0" in (before or b"") or b"\0" in after
	try:
		old, new = (before or b"").decode("utf-8"), after.decode("utf-8")
	except UnicodeDecodeError:
		binary, old, new = True, "", ""
	lines = (
		[] if binary else list(unified_diff(old.splitlines(True), new.splitlines(True), f"a/{path}", f"b/{path}", n=3))
	)
	added = sum(line.startswith("+") for line in lines[2:])
	removed = sum(line.startswith("-") for line in lines[2:])
	text = "".join(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n" for line in lines)
	raw = text.encode("utf-8")
	return FileChange(
		path,
		"create" if before is None else options["operation"],
		hashlib.sha256(before).hexdigest() if before is not None else None,
		hashlib.sha256(after).hexdigest(),
		raw[:limit].decode("utf-8", errors="ignore"),
		added,
		removed,
		len(raw) > limit,
		binary,
	)
