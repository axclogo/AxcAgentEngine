"""Typed tool bindings without a second agent loop. 类型化工具绑定，不再套一层 Agent 循环。"""

import inspect
from dataclasses import asdict, is_dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, create_model

from axc_agent_engine.extensions.declarations import CapabilityDeclaration, ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput
from axc_agent_engine.kernel import ServiceKey
from axc_agent_engine.plugins.game.godot.contracts import GODOT, GodotExport, GodotRun, GodotTest
from axc_agent_engine.plugins.general.development.app_project.contracts import PROJECTS, CommitRequest
from axc_agent_engine.plugins.general.development.app_release.contracts import RELEASES, ReleaseRequest
from axc_agent_engine.plugins.general.development.app_runtime.contracts import RUNTIME, CommandRequest, LaunchSpec
from axc_agent_engine.plugins.general.testing.interaction_test.contracts import (
	INTERACTION,
	Interaction,
	SessionSpec,
	TestPlan,
)

KEYS = (PROJECTS, RUNTIME, INTERACTION, GODOT, RELEASES)


def params(name, **fields):
	return create_model(name, __config__=ConfigDict(extra="forbid"), **fields)


SOURCE_ID = params("SourceIdentity", project_id=(str, ...), revision=(int | None, None))
SOURCE_TARGET = params("SourceTarget", project_id=(str, ...), revision=(int, ...), directory=(str, ...))
PROCESS_ID = params("ProcessIdentity", process_id=(str, ...))
SESSION_ID = params("SessionIdentity", session_id=(str, ...))
TEST_ID = params("TestIdentity", test_id=(str, ...))
DIRECTORY = params("Directory", directory=(str, ...))
RELEASE_ID = params("ReleaseIdentity", release_id=(str, ...))
PAGE = params("Page", after=(str, ""), limit=(int, 100))

BINDINGS: tuple[
	tuple[str, ServiceKey, str, type[BaseModel], bool, Literal["safe", "moderate", "dangerous"], str, str], ...
] = (
	(
		"source_list",
		PROJECTS,
		"list_projects",
		PAGE,
		False,
		"safe",
		"按项目 ID 游标分页读取项目最新版本",
		"List the latest project source versions using project-ID cursor pagination.",
	),
	(
		"app_list",
		RUNTIME,
		"list_processes",
		PAGE,
		False,
		"safe",
		"按进程 ID 游标分页读取持久运行记录",
		"List persistent application run records using process-ID cursor pagination.",
	),
	(
		"release_list",
		RELEASES,
		"list_releases",
		PAGE,
		False,
		"safe",
		"按交付 ID 游标分页读取持久交付记录",
		"List persistent delivery records using release-ID cursor pagination.",
	),
	(
		"play_active",
		INTERACTION,
		"active",
		params("Empty"),
		False,
		"safe",
		"读取当前活跃试玩会话 ID",
		"Read the current active playtest session ID.",
	),
	(
		"source_commit",
		PROJECTS,
		"commit",
		CommitRequest,
		True,
		"moderate",
		"保存显式文件清单、设计与素材引用为新源码版本",
		"Create an immutable source commit from the supplied workspace changes.",
	),
	(
		"source_read",
		PROJECTS,
		"read",
		SOURCE_ID,
		False,
		"safe",
		"读取固定或最新源码版本",
		"Read a fixed or latest source version.",
	),
	(
		"source_checkout",
		PROJECTS,
		"checkout",
		SOURCE_TARGET,
		False,
		"moderate",
		"将固定版本检出到新目录，不覆盖已有目录",
		"Check out a fixed source version into the workspace.",
	),
	(
		"source_history",
		PROJECTS,
		"history",
		params("History", project_id=(str, ...)),
		False,
		"safe",
		"读取源码版本历史",
		"Read immutable source history and version identifiers.",
	),
	(
		"source_diff",
		PROJECTS,
		"diff",
		params("Diff", project_id=(str, ...), before=(int, ...), after=(int, ...)),
		False,
		"safe",
		"对比两个源码版本的新增、删除及修改",
		"Compare two source versions and return their exact changes.",
	),
	(
		"source_archive",
		PROJECTS,
		"archive",
		params("Archive", project_id=(str, ...), revision=(int, ...), output=(str, ...)),
		False,
		"moderate",
		"打包固定源码版本为带校验清单的 ZIP",
		"Create a source archive for a fixed version.",
	),
	(
		"source_unpack",
		PROJECTS,
		"unpack",
		params("Unpack", archive=(str, ...), directory=(str, ...)),
		False,
		"moderate",
		"校验源码包后解包到新目录",
		"Unpack a source archive into the workspace.",
	),
	(
		"app_start",
		RUNTIME,
		"start",
		LaunchSpec,
		True,
		"dangerous",
		"显式启动有生命周期和日志上限的应用进程",
		"Start an application process with explicit lifecycle and log limits.",
	),
	(
		"app_command",
		RUNTIME,
		"command",
		CommandRequest,
		True,
		"dangerous",
		"执行安装、构建或测试命令并检查必需产物",
		"Run install, build or test commands and verify required artifacts.",
	),
	("app_read", RUNTIME, "read", PROCESS_ID, False, "safe", "读取应用进程状态", "Read application process status."),
	(
		"app_logs",
		RUNTIME,
		"logs",
		params("Logs", process_id=(str, ...), offset=(int, 0), limit=(int, 65536)),
		False,
		"safe",
		"按字节游标读取有界进程日志",
		"Read bounded application logs for a persisted process.",
	),
	(
		"app_stop",
		RUNTIME,
		"stop",
		PROCESS_ID,
		False,
		"moderate",
		"停止自己拥有的应用进程树",
		"Stop the application process tree owned by this session.",
	),
	(
		"app_restart",
		RUNTIME,
		"restart",
		PROCESS_ID,
		False,
		"dangerous",
		"停止旧进程，以新记录重启相同启动配置",
		"Stop the old process and restart the same launch configuration as a new record.",
	),
	(
		"play_open",
		INTERACTION,
		"open",
		SessionSpec,
		True,
		"moderate",
		"打开隔离玩家试玩会话",
		"Open an isolated player playtest session.",
	),
	(
		"play_inspect",
		INTERACTION,
		"inspect",
		params("Inspect", session_id=(str, ...), state=(bool, False)),
		False,
		"safe",
		"读取页面、错误日志及显式测试桥状态",
		"Inspect the current playtest session and available interaction targets.",
	),
	(
		"play_act",
		INTERACTION,
		"act",
		params("Act", session_id=(str, ...), action=(Interaction, ...)),
		False,
		"moderate",
		"执行语义定位、坐标、按键、触摸或测试桥操作",
		"Locate the target and perform one explicit coordinate, key, touch or test-bridge action.",
	),
	(
		"play_together",
		INTERACTION,
		"act_together",
		params("Together", actions=(dict[str, Interaction], ...)),
		False,
		"moderate",
		"对不同玩家会话同时执行动作",
		"Perform the supplied actions simultaneously for different player sessions.",
	),
	(
		"play_capture",
		INTERACTION,
		"capture",
		SESSION_ID,
		False,
		"moderate",
		"保存当前会话画面及内容哈希",
		"Capture the current session frame and persist its content hash.",
	),
	(
		"play_close",
		INTERACTION,
		"end",
		SESSION_ID,
		False,
		"moderate",
		"关闭玩家会话并保存录屏",
		"Close the player session and persist the recording.",
	),
	(
		"play_test",
		INTERACTION,
		"test",
		TestPlan,
		True,
		"moderate",
		"执行固定步骤和断言，保存可复查证据",
		"Run the supplied steps and assertions, then persist reproducible evidence.",
	),
	(
		"play_evidence",
		INTERACTION,
		"evidence",
		TEST_ID,
		False,
		"safe",
		"读取持久试玩结果并验证截图未变化",
		"Read persisted playtest evidence and verify that screenshots are unchanged.",
	),
	(
		"godot_inspect",
		GODOT,
		"inspect",
		DIRECTORY,
		False,
		"dangerous",
		"读取 Godot 实际项目设置与导出预设",
		"Inspect actual Godot project settings and export presets.",
	),
	(
		"godot_import",
		GODOT,
		"import_project",
		DIRECTORY,
		False,
		"dangerous",
		"导入 Godot 项目并检查错误日志",
		"Import the Godot project and inspect its error log.",
	),
	(
		"godot_run",
		GODOT,
		"run",
		GodotRun,
		True,
		"dangerous",
		"启动限帧的原生 Godot 项目或指定场景",
		"Run the native Godot project or selected scene with the configured frame limit.",
	),
	(
		"godot_export",
		GODOT,
		"export",
		GodotExport,
		True,
		"dangerous",
		"按显式 Godot 预设导出新构建或资源包",
		"Export a new build or resource pack using an explicit Godot preset.",
	),
	(
		"godot_test",
		GODOT,
		"test",
		GodotTest,
		True,
		"dangerous",
		"执行 Godot 原生输入、属性断言与可选渲染截图",
		"Run native Godot input and property assertions with optional rendered screenshots.",
	),
	(
		"godot_evidence",
		GODOT,
		"evidence",
		TEST_ID,
		False,
		"safe",
		"读取原生 Godot 试玩证据",
		"Read persisted native Godot test evidence.",
	),
	(
		"release_prepare",
		RELEASES,
		"prepare",
		ReleaseRequest,
		True,
		"moderate",
		"复制固定构建文件到独立交付记录",
		"Copy immutable build files into a separate delivery record.",
	),
	(
		"release_read",
		RELEASES,
		"read",
		RELEASE_ID,
		False,
		"safe",
		"读取交付记录及原发布作业状态",
		"Read the delivery record and original release job status.",
	),
	(
		"release_publish",
		RELEASES,
		"publish",
		RELEASE_ID,
		False,
		"dangerous",
		"在宿主允许时发布已准备产物",
		"Publish the prepared artifact only when the host explicitly allows it.",
	),
	(
		"release_reconcile",
		RELEASES,
		"reconcile",
		RELEASE_ID,
		False,
		"moderate",
		"查询原发布请求，不重新提交未知写入",
		"Inspect the original release request without resubmitting an unknown write.",
	),
	(
		"release_cancel",
		RELEASES,
		"cancel",
		RELEASE_ID,
		False,
		"moderate",
		"通过原发布请求取消仍进行的作业",
		"Cancel the running job through its original release request.",
	),
)
CAPABILITIES = tuple(CapabilityDeclaration(f"game_studio_{risk}", risk) for risk in ("safe", "moderate", "dangerous"))
DECLARATIONS = tuple(
	ToolDeclaration(
		name,
		description,
		name.replace("_", " "),
		description=description_en,
		parameters=model.model_json_schema(),
		invocation="agent",
		availability=None,
		capability=f"game_studio_{risk}",
		risk_level=risk,
		produces_file_changes=risk != "safe",
	)
	for name, _, _, model, _, risk, description, description_en in BINDINGS
)


def serializable(value):
	if isinstance(value, BaseModel):
		return value.model_dump(mode="json")
	if is_dataclass(value) and not isinstance(value, type):
		return asdict(value)
	if isinstance(value, dict):
		return {key: serializable(item) for key, item in value.items()}
	if isinstance(value, (list, tuple)):
		return [serializable(item) for item in value]
	return value


def execute_binding(service, method, model, wrapped):
	async def execute(args, context):
		request = model.model_validate(args)
		operation = getattr(service, method)
		result = (
			operation(request)
			if wrapped
			else operation(**{name: getattr(request, name) for name in model.model_fields})
		)
		if inspect.isawaitable(result):
			result = await result
		return ToolOutput(content=serializable(result), content_type="json")

	return execute


def tools(services):
	return [
		ToolDefinition.from_declaration(
			item,
			ToolExecution(
				execute=execute_binding(services[key], method, model, wrapped),
				is_read_only=risk == "safe",
				timeout=660,
			),
		)
		for item, (_, key, method, model, wrapped, risk, _, _) in zip(DECLARATIONS, BINDINGS, strict=True)
	]
