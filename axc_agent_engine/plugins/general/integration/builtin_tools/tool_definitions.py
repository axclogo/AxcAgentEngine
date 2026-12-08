"""Builtin tool definitions. 内置工具定义。"""

from datetime import UTC, datetime
from functools import partial

import httpx

from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.plugins.general.integration.builtin_tools.declarations import TOOL_DECLARATIONS

from .artifact_tools import BuiltinArtifactTools
from .command_tools import BuiltinCommandTools
from .file_mutation import mutate_file
from .file_tools import BuiltinFileTools
from .http_tools import (
	BuiltinHttpPolicy,
	BuiltinHttpTools,
)
from .path_policy import BuiltinPathPolicy
from .presenter import BuiltinCommandPresenter

_PATH_POLICY = BuiltinPathPolicy()
_HTTP_POLICY = BuiltinHttpPolicy()
_COMMAND_PRESENTER = BuiltinCommandPresenter()
_FILE_TOOLS = BuiltinFileTools(_PATH_POLICY)
_HTTP_TOOLS = BuiltinHttpTools(httpx, _HTTP_POLICY)
_COMMAND_TOOLS = BuiltinCommandTools(_PATH_POLICY, _COMMAND_PRESENTER)
_ARTIFACT_TOOLS = BuiltinArtifactTools()


def _tool(name: str, execute, is_read_only: bool = False) -> ToolDefinition:
	declaration = next(item for item in TOOL_DECLARATIONS if item.name == name)
	return ToolDefinition.from_declaration(
		declaration,
		ToolExecution(
			execute=execute,
			preview=partial(
				mutate_file, {"file_write": "write", "file_append": "append", "file_edit": "modify"}[name], preview=True
			)
			if name in {"file_write", "file_append", "file_edit"}
			else None,
			is_read_only=is_read_only,
		),
	)


async def _get_time(args: dict, context: dict) -> ToolOutput:
	now = datetime.now(UTC)
	data = {"utc": now.isoformat(), "timezone": args.get("timezone", "UTC")}
	return ToolOutput.json_output(data, summary=f"当前时间：{now.isoformat()}")


async def _file_read(args: dict, context: dict) -> ToolOutput:
	return await _FILE_TOOLS.read(args, context)


async def _file_list(args: dict, context: dict) -> ToolOutput:
	return await _FILE_TOOLS.list(args, context)


async def _file_glob(args: dict, context: dict) -> ToolOutput:
	return await _FILE_TOOLS.glob(args, context)


async def _file_tree(args: dict, context: dict) -> ToolOutput:
	return await _FILE_TOOLS.tree(args, context)


async def _file_info(args: dict, context: dict) -> ToolOutput:
	return await _FILE_TOOLS.info(args, context)


async def _file_write(args: dict, context: dict) -> ToolOutput:
	return await _FILE_TOOLS.write(args, context)


async def _file_append(args: dict, context: dict) -> ToolOutput:
	return await _FILE_TOOLS.append(args, context)


async def _file_edit(args: dict, context: dict) -> ToolOutput:
	return await _FILE_TOOLS.edit(args, context)


async def _http_request(args: dict, context: dict) -> ToolOutput:
	return await _HTTP_TOOLS.request(args, context)


async def _python_exec(args: dict, context: dict) -> ToolOutput:
	return await _COMMAND_TOOLS.python_exec(args, context)


async def _shell(args: dict, context: dict) -> ToolOutput:
	return await _COMMAND_TOOLS.shell(args, context)


async def _pip_install(args: dict, context: dict) -> ToolOutput:
	return await _COMMAND_TOOLS.pip_install(args, context)


async def _artifact_read(args: dict, context: dict) -> ToolOutput:
	return await _ARTIFACT_TOOLS.read(args, context)


async def _artifact_search(args: dict, context: dict) -> ToolOutput:
	return await _ARTIFACT_TOOLS.search(args, context)


async def _artifact_page(args: dict, context: dict) -> ToolOutput:
	return await _ARTIFACT_TOOLS.page(args, context)


def builtin_tool_definitions() -> dict[str, ToolDefinition]:
	tools = [
		_get_time_definition(),
		_file_read_definition(),
		_file_list_definition(),
		_file_grep_definition(),
		_file_glob_definition(),
		_file_tree_definition(),
		_file_info_definition(),
		_file_write_definition(),
		_file_append_definition(),
		_file_edit_definition(),
		_http_request_definition(),
		_python_exec_definition(),
		_shell_definition(),
		_pip_install_definition(),
		_artifact_read_definition(),
		_artifact_search_definition(),
		_artifact_page_definition(),
	]
	return {tool.name: tool for tool in tools}


def _get_time_definition() -> ToolDefinition:
	return _tool("get_time", _get_time, is_read_only=True)


def _file_read_definition() -> ToolDefinition:
	return _tool("file_read", _file_read, is_read_only=True)


def _file_list_definition() -> ToolDefinition:
	return _tool("file_list", _file_list, is_read_only=True)


def _file_grep_definition() -> ToolDefinition:
	return _tool("file_grep", _COMMAND_TOOLS.grep, is_read_only=True)


def _file_glob_definition() -> ToolDefinition:
	return _tool("file_glob", _file_glob, is_read_only=True)


def _file_tree_definition() -> ToolDefinition:
	return _tool("file_tree", _file_tree, is_read_only=True)


def _file_info_definition() -> ToolDefinition:
	return _tool("file_info", _file_info, is_read_only=True)


def _file_write_definition() -> ToolDefinition:
	return _tool("file_write", _file_write)


def _file_append_definition() -> ToolDefinition:
	return _tool("file_append", _file_append)


def _file_edit_definition() -> ToolDefinition:
	return _tool("file_edit", _file_edit)


def _http_request_definition() -> ToolDefinition:
	return _tool("http_request", _http_request)


def _python_exec_definition() -> ToolDefinition:
	return _tool("python_exec", _python_exec)


def _shell_definition() -> ToolDefinition:
	return _tool("shell", _shell)


def _pip_install_definition() -> ToolDefinition:
	return _tool("pip_install", _pip_install)


def _artifact_read_definition() -> ToolDefinition:
	return _tool("artifact_read", _artifact_read, is_read_only=True)


def _artifact_search_definition() -> ToolDefinition:
	return _tool("artifact_search", _artifact_search, is_read_only=True)


def _artifact_page_definition() -> ToolDefinition:
	return _tool("artifact_page", _artifact_page, is_read_only=True)
