"""Builtin plugin registry.
中文：内置插件注册表。"""

from axc_agent_engine.plugins.builtin_tools.plugin import BuiltinToolsPlugin
from axc_agent_engine.plugins.collaboration.plugin import CollaborationPlugin
from axc_agent_engine.plugins.compress.plugin import CompressPlugin
from axc_agent_engine.plugins.cost_statistics.plugin import CostStatisticsPlugin
from axc_agent_engine.plugins.graph.plugin import GraphPlugin
from axc_agent_engine.plugins.hooks.plugin import HooksPlugin
from axc_agent_engine.plugins.human_in_the_loop.plugin import HumanInTheLoopPlugin
from axc_agent_engine.plugins.knowledge.plugin import KnowledgePlugin
from axc_agent_engine.plugins.mcp.plugin import MCPPlugin
from axc_agent_engine.plugins.memory.plugin import MemoryPlugin
from axc_agent_engine.plugins.output_format.plugin import OutputFormatPlugin
from axc_agent_engine.plugins.por.plugin import PORPlugin
from axc_agent_engine.plugins.post_process.plugin import PostProcessPlugin
from axc_agent_engine.plugins.react.plugin import ReActPlugin
from axc_agent_engine.plugins.reflexion.plugin import ReflexionPlugin
from axc_agent_engine.plugins.repetition_guard.plugin import RepetitionGuardPlugin
from axc_agent_engine.plugins.risk_guard.plugin import RiskGuardPlugin
from axc_agent_engine.plugins.safety.plugin import SafetyPlugin
from axc_agent_engine.plugins.sessions.plugin import SessionsPlugin
from axc_agent_engine.plugins.skill.plugin import SkillPlugin
from axc_agent_engine.plugins.swarm.plugin import SwarmPlugin
from axc_agent_engine.plugins.tracing.plugin import TracingPlugin

AVAILABLE_BUILTIN_PLUGINS = {
	"react": ReActPlugin,
	"por": PORPlugin,
	"builtin_tools": BuiltinToolsPlugin,
	"collaboration": CollaborationPlugin,
	"compress": CompressPlugin,
	"cost_statistics": CostStatisticsPlugin,
	"graph": GraphPlugin,
	"hooks": HooksPlugin,
	"human_in_the_loop": HumanInTheLoopPlugin,
	"knowledge": KnowledgePlugin,
	"mcp": MCPPlugin,
	"memory": MemoryPlugin,
	"output_format": OutputFormatPlugin,
	"post_process": PostProcessPlugin,
	"reflexion": ReflexionPlugin,
	"repetition_guard": RepetitionGuardPlugin,
	"risk_guard": RiskGuardPlugin,
	"safety": SafetyPlugin,
	"sessions": SessionsPlugin,
	"skill": SkillPlugin,
	"swarm": SwarmPlugin,
	"tracing": TracingPlugin,
}
