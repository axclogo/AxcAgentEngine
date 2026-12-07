"""Builtin plugin registry. 内置插件注册表。"""

from axc_agent_engine.plugins.general.context.compress.plugin import CompressPlugin
from axc_agent_engine.plugins.general.context.graph.plugin import GraphPlugin
from axc_agent_engine.plugins.general.context.knowledge.plugin import KnowledgePlugin
from axc_agent_engine.plugins.general.context.memory.plugin import MemoryPlugin
from axc_agent_engine.plugins.general.coordination.collaboration.plugin import CollaborationPlugin
from axc_agent_engine.plugins.general.coordination.sessions.plugin import SessionsPlugin
from axc_agent_engine.plugins.general.coordination.swarm.plugin import SwarmPlugin
from axc_agent_engine.plugins.general.governance.human_in_the_loop.plugin import HumanInTheLoopPlugin
from axc_agent_engine.plugins.general.governance.repetition_guard.plugin import RepetitionGuardPlugin
from axc_agent_engine.plugins.general.governance.risk_guard.plugin import RiskGuardPlugin
from axc_agent_engine.plugins.general.governance.safety.plugin import SafetyPlugin
from axc_agent_engine.plugins.general.integration.builtin_tools.plugin import BuiltinToolsPlugin
from axc_agent_engine.plugins.general.integration.hooks.plugin import HooksPlugin
from axc_agent_engine.plugins.general.integration.mcp.plugin import MCPPlugin
from axc_agent_engine.plugins.general.integration.skill.plugin import SkillPlugin
from axc_agent_engine.plugins.general.integration.webfetch.plugin import WebFetchPlugin
from axc_agent_engine.plugins.general.observability.cost_statistics.plugin import CostStatisticsPlugin
from axc_agent_engine.plugins.general.observability.tracing.plugin import TracingPlugin
from axc_agent_engine.plugins.general.output.output_format.plugin import OutputFormatPlugin
from axc_agent_engine.plugins.general.output.post_process.plugin import PostProcessPlugin
from axc_agent_engine.plugins.general.reasoning.codeact.plugin import CodeActPlugin
from axc_agent_engine.plugins.general.reasoning.eo.plugin import EOPlugin
from axc_agent_engine.plugins.general.reasoning.por.plugin import PORPlugin
from axc_agent_engine.plugins.general.reasoning.ptc.plugin import PTCPlugin
from axc_agent_engine.plugins.general.reasoning.react.plugin import ReActPlugin
from axc_agent_engine.plugins.general.reasoning.reflexion.plugin import ReflexionPlugin

BUILTIN_PLUGINS = {
	"eo": EOPlugin,
	"codeact": CodeActPlugin,
	"ptc": PTCPlugin,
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
	"webfetch": WebFetchPlugin,
	"tracing": TracingPlugin,
}
