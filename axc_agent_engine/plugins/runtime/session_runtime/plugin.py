"""Session construction through an injected provider. 通过注入提供者创建会话。"""

from pathlib import Path

from axc_agent_engine.extensions.runtime_services import MESSAGE_STORE_FACTORY, SESSION_FACTORY
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.runtime.session_runtime.manager import SessionManager
from axc_agent_engine.plugins.runtime.session_runtime.messages import MessageStore


def setup(scope: Scope) -> None:
	scope.provide(SESSION_FACTORY, SessionManager)
	scope.provide(MESSAGE_STORE_FACTORY, MessageStore)


plugin = Plugin(
	load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
	setup,
	services=(SESSION_FACTORY, MESSAGE_STORE_FACTORY),
)
