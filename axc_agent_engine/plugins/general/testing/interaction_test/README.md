# Interaction testing

`interaction_plugin(driver, root, max_sessions=2)` publishes `INTERACTION`. `PlaywrightDriver(browser, allowed_origins=(...))` accepts a host-owned browser and creates isolated contexts; the optional Playwright dependency is installed by the host, not imported by the default engine. Open/inspect/act/act_together/capture/end work without UI. Actions include semantic and coordinate clicks, fill, keys, touch, resize and an explicit `globalThis.__axcPlaytest` bridge (snapshot/reset/step/setSeed). Missing bridges fail; no invented game state. Contexts default to 640×360 and expire after 60 seconds; holds/waits cap at 5 seconds. Recording is selected at open and finalized on close; the host must install Playwright's FFmpeg runtime if recording. `test(TestPlan)` executes fixed assertions and captures; `evidence` rechecks screenshot hashes. Caller-supplied source_digest is an identifier, not independent proof that a URL serves that source. Errors/configuration failures raise; quality checks record false. Screenshots alone do not establish visual quality. Host shutdown closes contexts, never the injected browser. The origin allowlist controls initial navigation, not a network sandbox; hosts isolate untrusted applications.

Package identity, entrypoint and interface declarations live in [manifest.json](manifest.json). No YAML or default bundle changes are required. Public host exports are explicit in [host.py](host.py).

Full composition and executable examples: [Game Studio](../../../game/game_studio/README.md). Regression and public host acceptance: `tests/game_studio/`.

`active()` lists active session IDs. Inject an `InteractionDriver` for other testing backends.

Session shutdown bypasses action locks so the driver can terminate blocked browser evaluation. Concurrent end calls share one close; cancelling a close waiter does not abandon resource release. Drivers must abort their owned session operations when closed. Local browser stop acceptance requires context release within five seconds, while the host browser stays connected.
