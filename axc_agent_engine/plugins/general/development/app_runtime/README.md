# Application processes

`runtime_plugin(root, driver, commands, max_processes=1)` publishes `RUNTIME`. `LocalProcessDriver` is an explicit POSIX implementation; `commands` implements existing `CommandExecutor`. No executable is selected or installed automatically. `start(LaunchSpec)`, `read`, byte-cursor `logs`, `stop`, `restart`, and `command(CommandRequest)` support static previews, package-manager scripts, native engines and builds. `static_launch(directory, port)` creates a loopback-only server command with byte ranges and COOP/COEP headers for WASM. Supply an explicit free port. Default process lifetime is 300 seconds, logs 8 MB, one process; no universal CPU guarantee applies to arbitrary user commands. Scope shutdown cancels builds and stops owned process trees, but does not close injected drivers/executors. Use a unique record root per live host. After a crash, old active records become unknown and are never killed by a stale PID; the host reconciles them. Importing a project never executes it.

Package identity, entrypoint and interface declarations live in [manifest.json](manifest.json). No YAML or default bundle changes are required. Public host exports are explicit in [host.py](host.py).

Full composition and executable examples: [Game Studio](../../../game/game_studio/README.md). Regression and public host acceptance: `tests/game_studio/`.

`list_processes` exposes discoverable records for code and UI callers; cursor pages are ordered by ID.

`ProcessRecord.resource_id` retains the driver identity (PID for POSIX), for observation rather than blind post-restart termination. After independently confirming the old process stopped, the host calls `resolve_stopped(process_id, evidence)`. This acknowledgement is deliberately absent from Agent tools.

Static previews reject index-file symlinks outside the configured root. If a served file is truncated mid-response, the request fails instead of looping on end-of-file.

Starting processes reserve capacity once, including the interval before readiness. Failed startup keeps its handle until termination succeeds, so host shutdown can retry cleanup. Shutdown cancels and joins pending starts/builds before stopping remaining processes; it does not race two terminators against the same startup handle.

Local process stop allows two seconds for SIGTERM, then sends SIGKILL to the owned process group and joins it. Cancelling the stop caller does not revoke termination. Local acceptance requires stop and resource reclamation within five seconds; injected process drivers remain responsible for their own termination contract.

Stopping a starting process cancels and joins its launch before confirming stopped. It cannot resume startup after the stop receipt. The POSIX driver first sends SIGTERM, then SIGKILL after two seconds; local stop acceptance requires resource release within five seconds.
