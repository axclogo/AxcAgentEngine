"""Freeze the public surface and require exercised facade imports. 冻结公开表面并要求每个门面导出有实际使用。"""

import ast
import dataclasses
import inspect
import json
from enum import Enum
from pathlib import Path
from types import UnionType
from typing import Annotated, Literal, Union, get_args, get_origin, get_type_hints, is_typeddict

from pydantic import BaseModel

from axc_agent_engine import host

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = Path(__file__).with_name("host_api.json")
PUBLIC_INTERFACES = (
	"ProgramExecutor",
	"LocalPythonProgramExecutor",
	"Host",
	"Agent",
	"AgentTemplate",
	"TaskRuntime",
	"Requirements",
	"PluginRegistry",
	"ToolCatalog",
	"InteractionChannel",
	"VerifierRegistry",
	"CheckpointStore",
	"ArtifactStore",
	"KVStore",
	"MessagePersistence",
	"SpanStore",
	"VectorStore",
	"MessageBus",
	"AuditSink",
	"CommandExecutor",
	"WorkspaceCommandExecutor",
	"InputProvider",
	"LLMProvider",
	"TaskStore",
	"TaskArtifactStore",
	"WorkspaceProvider",
)
CONFIGURATION_TYPES = (
	"GitWorktreeProvider",
	"ProgramRequest",
	"ProgramResult",
	"LocalPythonProgramExecutor",
	"HostServices",
	"ConcurrencyConfig",
	"RunOptions",
	"LLMConfig",
	"AgentModels",
	"TaskResources",
	"CommandSpec",
	"ArtifactLifetime",
	"InMemoryCheckpointStore",
	"InMemoryKVStore",
	"InMemoryArtifactStore",
	"InMemoryMessageBus",
	"RateLimitedProvider",
	"WorkspaceCommandExecutor",
	"ToolDeclaration",
	"CapabilityDeclaration",
	"PluginDeclaration",
	"ConfigAvailability",
	"ResourceAvailability",
	"ToolCallOptions",
	"ToolCallError",
	"ToolCallResult",
)


def type_name(annotation):
	"""Describe public types independently of implementation modules. 描述公开类型，不绑定实现模块。"""
	for name in host.__all__:
		if annotation is getattr(host, name):
			return name
	if annotation is None or annotation is type(None):
		return "None"
	if isinstance(annotation, list):
		return "[" + ", ".join(type_name(item) for item in annotation) + "]"
	origin, args = get_origin(annotation), get_args(annotation)
	if origin in (Union, UnionType):
		return " | ".join(sorted(type_name(item) for item in args))
	if origin is Literal:
		return "Literal[" + ", ".join(repr(item) for item in args) + "]"
	if origin is Annotated:
		return "Annotated[" + type_name(args[0]) + ", " + ", ".join(map(repr, args[1:])) + "]"
	if origin is not None:
		return type_name(origin) + "[" + ", ".join(type_name(item) for item in args) + "]"
	return getattr(annotation, "__name__", str(annotation))


def signature_contract(callable_object, namespace=None):
	localns = vars(host) | (namespace or {})
	hint_source = callable_object
	if inspect.isclass(callable_object) and not dataclasses.is_dataclass(callable_object):
		hint_source = callable_object.__init__
	hints = get_type_hints(hint_source, localns=localns)
	signature = inspect.signature(callable_object)
	parameters = []
	for parameter in signature.parameters.values():
		item = {"name": parameter.name, "kind": parameter.kind.name}
		annotation = hints.get(parameter.name, parameter.annotation)
		if annotation is not inspect.Parameter.empty:
			item["type"] = type_name(annotation)
		if parameter.default is not inspect.Parameter.empty:
			item["default"] = repr(parameter.default)
		parameters.append(item)
	result = {"parameters": parameters}
	annotation = hints.get("return", signature.return_annotation)
	if annotation is not inspect.Signature.empty:
		result["return"] = type_name(annotation)
	return result


def interface_contract(interface, namespace=None):
	members = {}
	for key, value in inspect.getmembers(interface):
		if key.startswith("_"):
			continue
		if isinstance(value, property):
			members[key] = signature_contract(value.fget, namespace)
		elif inspect.isfunction(value):
			members[key] = signature_contract(value, namespace)
	members["attributes"] = {
		key: type_name(value)
		for key, value in get_type_hints(interface, localns=vars(host) | (namespace or {})).items()
		if not key.startswith("_")
	}
	return members


def data_contract(data_type, namespace=None):
	"""Freeze DTO inputs without copying validators or implementation details. 冻结 DTO 输入，不复制校验实现。"""
	if is_typeddict(data_type):
		return {
			key: {"type": type_name(value), "required": key in data_type.__required_keys__}
			for key, value in get_type_hints(
				data_type, localns=vars(host) | (namespace or {}), include_extras=True
			).items()
		}
	if issubclass(data_type, BaseModel):
		return {
			key: {
				"type": type_name(field.rebuild_annotation()),
				"required": field.is_required(),
				"default": repr(field.default),
				"factory": type_name(field.default_factory) if field.default_factory else None,
			}
			for key, field in data_type.model_fields.items()
		}
	hints = get_type_hints(data_type, localns=vars(host) | (namespace or {}), include_extras=True)
	return {
		field.name: {
			"type": type_name(hints[field.name]),
			"init": field.init,
			"keyword_only": field.kw_only,
			"required": field.default is dataclasses.MISSING and field.default_factory is dataclasses.MISSING,
			"default": repr(field.default) if field.default is not dataclasses.MISSING else None,
			"factory": type_name(field.default_factory) if field.default_factory is not dataclasses.MISSING else None,
		}
		for field in dataclasses.fields(data_type)
		if not field.name.startswith("_")
	}


def public_contract():
	data, enums, functions = {}, {}, {}
	for name in host.__all__:
		value = getattr(host, name)
		if inspect.isfunction(value):
			functions[name] = signature_contract(value)
		elif inspect.isclass(value):
			if issubclass(value, Enum):
				enums[name] = {key: member.value for key, member in value.__members__.items()}
			elif is_typeddict(value) or dataclasses.is_dataclass(value) or issubclass(value, BaseModel):
				data[name] = data_contract(value)
	return {
		"exports": host.__all__,
		"functions": functions,
		"data": data,
		"enums": enums,
		"constructors": {name: signature_contract(getattr(host, name)) for name in CONFIGURATION_TYPES},
		"methods": {name: interface_contract(getattr(host, name)) for name in PUBLIC_INTERFACES},
	}


def test_public_names_signatures_defaults_and_types_remain_frozen():
	assert public_contract() == json.loads(SNAPSHOT.read_text()), (
		"Update MIGRATION.md when changing the public contract"
	)
	assert len(host.__all__) == len(set(host.__all__))
	assert not {"Kernel", "Scope", "Plugin", "AgentPort", "TaskRuntimePort", "create_agent_host"} & set(host.__all__)


def test_every_facade_export_is_used_by_an_executable_test():
	used = set()
	for path in (ROOT / "tests").rglob("test_*.py"):
		if path == Path(__file__).resolve():
			continue
		tree = ast.parse(path.read_text())
		references = {
			node.id for node in ast.walk(tree) if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load)
		}
		for node in ast.walk(tree):
			if isinstance(node, ast.ImportFrom) and node.module == "axc_agent_engine.host":
				used.update(alias.name for alias in node.names if (alias.asname or alias.name) in references)
	assert set(host.__all__) <= used, f"Untested facade exports: {sorted(set(host.__all__) - used)}"
