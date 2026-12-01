"""Shared dry-run and commit path for file tools. 文件工具共用的预览与写入路径。"""

import asyncio
import hashlib
import os
import tempfile
from pathlib import Path
from threading import Lock

from axc_agent_engine.extensions.execution_hooks import current_execution_hooks
from axc_agent_engine.extensions.file_change import file_change
from axc_agent_engine.extensions.tool_output import ToolOutput

from .path_policy import BuiltinPathPolicy

_MUTATION_LOCK = Lock()


async def mutate_file(operation: str, args: dict, context: dict, preview: bool = False) -> ToolOutput:
	try:
		return await asyncio.to_thread(_mutate, operation, args, context, preview)
	except (OSError, ValueError) as exc:
		return ToolOutput.error(str(exc))


def _mutate(operation: str, args: dict, context: dict, preview: bool) -> ToolOutput:
	if not args.get("path"):
		raise ValueError("path cannot be empty")
	if not context.get("workspace"):
		raise ValueError("Workspace is required for file changes")
	policy = BuiltinPathPolicy()
	with _MUTATION_LOCK:
		path = Path(policy.resolve_workspace_path(args["path"], context))
		relative = path.relative_to(Path(context["workspace"]).resolve()).as_posix()
		before = path.read_bytes() if path.exists() else None
		digest = hashlib.sha256(before).hexdigest() if before is not None else None
		approved = context.get("approved_file_changes")
		if approved is not None and (
			len(approved) != 1 or approved[0]["path"] != relative or approved[0]["before_sha256"] != digest
		):
			raise ValueError("文件在审批期间已被修改")
		if args.get("expected_sha256") is not None and args["expected_sha256"] != digest:
			raise ValueError("File changed since read. Read it again before writing.")
		after, data = _contents(operation, args, before)
		change = file_change(
			relative,
			before,
			after,
			{
				"operation": "append" if operation == "append" else "modify",
				"diff_max_bytes": context.get("diff_max_bytes", 200 * 1024),
			},
		)
		if approved is not None and approved[0]["after_sha256"] != change.after_sha256:
			raise ValueError("审批后的工具参数已被修改")
		if not preview:
			_replace_bytes(path, after)
		return ToolOutput(
			content={"success": True, "path": args["path"], **data},
			content_type="json",
			summary=f"文件变更：{relative}，{len(after)} 字节",
			metadata={
				"file_changes": [change.to_dict()],
				**(current_execution_hooks().file_receipt(path) if not preview else {}),
			},
		)


def _contents(operation: str, args: dict, before: bytes | None) -> tuple[bytes, dict]:
	if operation == "modify":
		old = args.get("old_string", "")
		if not old:
			raise ValueError("old_string cannot be empty")
		if before is None:
			raise ValueError(f"File not found: {args['path']}")
		text = before.decode("utf-8")
		count = text.count(old)
		if not count:
			raise ValueError(f"No matching text found (file_length={len(text)})")
		if count > 1 and not args.get("replace_all", False):
			raise ValueError(f"找到 {count} 处匹配，请设置 replace_all=true 或提供更精确的文本")
		return text.replace(old, args.get("new_string", "")).encode("utf-8"), {"replacements": count}
	content = args.get("content", "").encode("utf-8")
	if operation == "append":
		if before is None and not args.get("create", True):
			raise ValueError(f"File not found: {args['path']}")
		return (before or b"") + content, {"bytes_appended": len(content)}
	return content, {"bytes": len(content)}


def _replace_bytes(path: Path, content: bytes) -> None:
	"""Stage and atomically replace inside the workspace. 在工作区内暂存并原子替换。"""
	path.parent.mkdir(parents=True, exist_ok=True)
	with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as pending:
		staged = Path(pending.name)
	try:
		staged.write_bytes(content)
		if path.exists():
			staged.chmod(path.stat().st_mode)
		os.replace(staged, path)
	finally:
		staged.unlink(missing_ok=True)
