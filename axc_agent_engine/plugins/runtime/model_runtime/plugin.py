"""Model invocation provider using host-owned models. 使用宿主模型的调用提供者。"""

from pathlib import Path

from axc_agent_engine.extensions.model_calls import AUXILIARY_MODEL
from axc_agent_engine.extensions.runtime_services import MODEL_CALLER_FACTORY, MODEL_RUN
from axc_agent_engine.kernel import Plugin, Scope, load_manifest
from axc_agent_engine.plugins.runtime.model_runtime.caller import LLMCaller
from axc_agent_engine.plugins.runtime.model_runtime.calls import auxiliary_text, model_run


def setup(scope: Scope) -> None:
	scope.provide(MODEL_CALLER_FACTORY, LLMCaller)
	scope.provide(MODEL_RUN, model_run)
	scope.provide(AUXILIARY_MODEL, auxiliary_text)


plugin = Plugin(
	load_manifest(Path(__file__).with_name("manifest.json"), entrypoint="runtime"),
	setup,
	services=(MODEL_CALLER_FACTORY, MODEL_RUN, AUXILIARY_MODEL),
)
