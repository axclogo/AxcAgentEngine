# Application project versions

`project_plugin(store)` publishes `PROJECTS`. Inject a host-owned `SQLiteSourceStore(root)`. `commit(CommitRequest)` snapshots an explicit file allowlist, design text, engine identifier and media asset IDs. Revision zero creates a project; subsequent writes require the current revision. `read`, `history`, `diff`, `checkout`, `archive`, and `unpack` operate on immutable source revisions. Checkout/unpack require new destinations; ZIP imports validate every file hash and reject traversal, duplicates and quota excess. The source directory must exclude the store. Files omitted from the allowlist are not delivered. Asset IDs reference media_assets; this plugin does not generate assets or automatically pin them. Hosts retain referenced media and close the store after host shutdown.

Package identity, entrypoint and interface declarations live in [manifest.json](manifest.json). No YAML or default bundle changes are required. Public host exports are explicit in [host.py](host.py).

Full composition and executable examples: [Game Studio](../../../game/game_studio/README.md). Regression and public host acceptance: `tests/game_studio/`.

`list_projects` exposes discoverable records for code and UI callers; cursor pages are ordered by ID.

Failed blob writes clean up their staging files and do not create a source revision. The original storage error propagates; the host can retry after restoring storage.
