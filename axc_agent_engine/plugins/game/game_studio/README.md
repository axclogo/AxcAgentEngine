# Game studio functional plugins

This optional composition supports code-first design, versioning, build, preview, interaction, verification and delivery. WebUI owns presentation. The reference is [OhMyGame ae465347](https://github.com/WhiteTowerAI/ohmygame/tree/ae465347b11e4c15b2e4aefdcf9113cfd4dbaf9b); no application code was copied.

| Plugin | Responsibility | Service |
| --- | --- | --- |
| [app_project](../../general/development/app_project/README.md) | Design, asset references, immutable source versions, diff/checkout/ZIP | `PROJECTS` |
| [app_runtime](../../general/development/app_runtime/README.md) | Explicit build commands, preview processes, logs and cleanup | `RUNTIME` |
| [interaction_test](../../general/testing/interaction_test/README.md) | Isolated players, actions, screenshots/video and assertions | `INTERACTION` |
| [godot](../godot/README.md) | Godot 4.5+ inspection/import/run/export/native tests | `GODOT` |
| [game_services](../game_services/README.md) | Rooms, events, shared state, player saves and rankings | `GAME_DATA` |
| [app_release](../../general/development/app_release/README.md) | Fixed delivery files, publication intent and original-job reconciliation | `RELEASES` |
| game_studio | Optional Agent tool bindings for the production services | `GameStudioPlugin` |

Reuse builtin_tools/CodeAct for source editing, existing host command executors for explicit dependency installation, and media_generation/media_generation_batches/media_assets/media_processing/media_transforms/media_workflow for media. Host-selected AgentModels still controls text providers; a text model does not implicitly provide image, 3D or speech generation. External media generation retains its original authorization, budgets and durable job IDs.

There is no new reasoning loop: POR plans, ReAct/CodeAct operates, EO verifies against immutable task contracts. This is an optional tool composition, not a default bundle. Generic services can be used independently for ordinary applications.

## Code-only composition

The host creates an exclusive B-project root, its own stores, command executor and optional browser. `project_plugin(store)`, `runtime_plugin(root, driver, commands)`, `interaction_plugin(driver, root)`, `godot_plugin(executable, root)`, `game_data_plugin(store)` and `release_plugin(root, publisher)` are explicitly supplied to `create_host(runtime_plugins=...)`. Each owning `host.py` defines its public exports. See the complete composition in the [Chinese guide](README.zh-CN.md#纯代码装配); it performs no application launch.

Omit interaction_test if no browser is needed. Godot requires only RUNTIME. Scope shutdown releases owned sessions/processes; stores, browser and publishing clients remain host-owned. The host closes these after engine consumers stop. LocalProcessDriver is POSIX; Windows requires an injected process-tree driver. Arbitrary application execution is not a security sandbox.

```python
from axc_agent_engine.plugins.game.godot.host import GODOT, GodotTest, GodotStep

godot = host.capabilities.require(GODOT)
# These operations execute Godot and require host authorization. 这些操作运行 Godot，需宿主授权。
info = await godot.inspect(project_directory)
await godot.import_project(project_directory)
result = await godot.test(
	GodotTest(
		directory=project_directory,
		steps=(
			GodotStep(kind="action", name="ui_accept"),
			GodotStep(kind="assert", property="score", value=1),
		),
	)
)
```

InputMap actions, nodes and properties must exist. Missing resources fail explicitly. Headless mode is default and cannot capture images; rendered tests explicitly request headless=False. RUNTIME.stop closes native runs. GodotExport names an existing preset and new output directory. Web/desktop/mobile exports require host-supplied matching templates and platform SDKs. Godot retains its own user:// and editor data rules; use an isolated host environment, such as official self-contained mode, to avoid shared project data. Plugins do not rewrite global environment, home directories or project configuration.

## Agent tools and independent acceptance

Register GameStudioPlugin from [host.py](host.py) alongside existing reasoning plugins, enable game_studio in Agent YAML and explicitly authorize game_studio_safe/moderate/dangerous capabilities. Exact tools and schemas are in [tools.py](tools.py). Enable the composition only when all declared production services are present. The model cannot grant publish authorization.

godot_verifier/GODOT_RULE_SCHEMA independently reruns the contract's native plan and compares the candidate and exact source version before/after execution. interaction_verifier/INTERACTION_RULE_SCHEMA reruns fixed browser assertions and requires the host's current_source_digest() to attest the actual served preview. Retain a child scope borrowing services for the verifier lifetime. Never accept an Agent-supplied passed flag. Failed pinned revisions require a new revision and host contract continuation. Tool/resource errors propagate rather than becoming quality feedback. Candidate submission is not task acceptance. Screenshots alone do not prove visual quality; visual reviewers need an actual multimodal input contract.

## Dependencies, ownership and validation

Identity, entrypoints and service requirements are declared in [manifest.json](manifest.json); there are no hard plugin dependencies. No defaults, frozen existing APIs, kernel, global documents or model/key ownership change. Public-contract boundary tests add only the new modules.

Playwright and its recording FFmpeg resource are optional host dependencies; Godot/templates/package managers/platform SDKs are explicit host resources. Pure Python checks use injected test ports: `pytest tests/game_studio/test_sources.py tests/game_studio/test_offline.py tests/game_studio/test_data_release.py`. Actual process/browser/Godot suites are separate and need explicit execution permission and corresponding environment variables. Offline tests do not accept real engine behavior, visual quality, export targets or hosting. This development task respects the user's prohibition on application launches and leaves those acceptance paths unexecuted. Cross-component assessment instructions are in [INTEGRATION_REVIEW.txt](INTEGRATION_REVIEW.txt).
