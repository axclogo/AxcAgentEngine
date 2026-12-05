# Application releases

`release_plugin(root, publisher, allow_publish=False)` publishes `RELEASES`. prepare copies an explicit build file set to a new immutable delivery directory with hashes and source identifier. read inspects records. publish requires the host flag and one untouched prepared release; writes intent before calling the host-owned Publisher. Pending/unknown outcomes only use reconcile/cancel with the original request ID; no automatic resubmission. A crash during submit becomes unknown on restart. Publisher must support querying by request ID even when its original response was lost. DirectoryPublisher(root) is a concrete atomic local-filesystem destination, returns file:// locations, and is not public web hosting. External hosting adapters, credentials and transport remain host-owned. Shutdown cancels in-flight calls while preserving unknown effects and never closes the external publisher. Resource failures propagate; never reinterpret them as quality feedback.

Package identity, entrypoint and interface declarations live in [manifest.json](manifest.json). No YAML or default bundle changes are required. Public host exports are explicit in [host.py](host.py).

Full composition and executable examples: [Game Studio](../../../game/game_studio/README.md). Regression and public host acceptance: `tests/game_studio/`.

`list_releases` exposes discoverable records for code and UI callers; cursor pages are ordered by ID.

DirectoryPublisher copies only manifest-listed files and verifies their staged hashes before the atomic publication. Invalid publication IDs fail before any files are written; extra files in the prepared directory are not delivered.

Preparation writes its files and record in one staging directory before making the release visible. A failed record write leaves no orphan release directory.
