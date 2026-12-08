"""Atomic storyboard edits over the existing project revision contract. 基于现有项目版本契约的原子分镜修改。"""

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from axc_agent_engine.extensions.declarations import ToolDeclaration
from axc_agent_engine.extensions.schema import ToolDefinition, ToolExecution
from axc_agent_engine.extensions.tool_output import ToolOutput

from .contracts import Project, Shot


class StoryboardEdit(BaseModel):
	model_config = ConfigDict(extra="forbid")
	project_id: str
	expected_revision: int = Field(ge=1)
	append: tuple[Shot, ...] = ()
	update: dict[str, dict[str, JsonValue]] = Field(default_factory=dict)
	remove: tuple[str, ...] = ()


DECLARATION = ToolDeclaration(
	"video_storyboard_edit",
	"编辑分镜",
	"Edit storyboard",
	capability="video_project_write",
	risk_level="moderate",
	produces_file_changes=True,
	description=(
		"Atomically append, update or remove storyboard rows at a fixed revision while retaining assets and history."
	),
	parameters=StoryboardEdit.model_json_schema(),
	invocation="agent",
	availability=None,
)


def tool(service):
	async def execute(arguments, context):
		request = StoryboardEdit.model_validate(arguments)
		project = service.read(request.project_id, request.expected_revision).project
		identities = {shot.id for shot in project.shots}
		if not request.append and not request.update and not request.remove:
			raise ValueError("Storyboard edit cannot be empty")
		if not (set(request.update) | set(request.remove)) <= identities:
			raise ValueError("Storyboard edit references unknown shots")
		if set(request.update) & set(request.remove) or len(set(request.remove)) != len(request.remove):
			raise ValueError("Conflicting or duplicate storyboard operations")
		shots = []
		for shot in project.shots:
			if shot.id in request.remove:
				continue
			changes = request.update.get(shot.id, {})
			if "id" in changes:
				raise ValueError("Shot identity cannot change")
			shots.append(Shot.model_validate({**shot.model_dump(), **changes}))
		updated = Project.model_validate(
			{**project.model_dump(), "shots": [shot.model_dump() for shot in (*shots, *request.append)]}
		)
		result = service.save(updated, request.expected_revision)
		return ToolOutput(content=result.model_dump(mode="json"), content_type="json")

	return ToolDefinition.from_declaration(DECLARATION, ToolExecution(execute=execute, is_read_only=False, timeout=360))
