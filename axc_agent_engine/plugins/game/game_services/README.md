# Game data services

`game_data_plugin(store)` publishes `GAME_DATA`, using host-owned `SQLiteGameData(path)`. `Player(game, subject)` is a trusted identity supplied after HOST authentication; never accept arbitrary client subjects. No login provider, HTTP listener or credentials are embedded. Rooms implement bounded membership, owner transfer on leave, revision-checked owner state, sequence-cursor messages and closed rooms. Saves isolate game/player/slot and require compare-and-swap revisions. Leaderboards store the highest finite score with deterministic ties. Payloads cap at 64 KiB; event pages cap at 100. The host validates scores and applies quotas/retention, authorization and transport (HTTP/WebSocket) as needed. This is durable room coordination, not an authoritative real-time physics server. No Agent tools expose player impersonation. Hosts close the store after engine consumers stop.

Package identity, entrypoint and interface declarations live in [manifest.json](manifest.json). No YAML or default bundle changes are required. Public host exports are explicit in [host.py](host.py).

Full composition and executable examples: [Game Studio](../game_studio/README.md). Regression and public host acceptance: `tests/game_studio/`.
