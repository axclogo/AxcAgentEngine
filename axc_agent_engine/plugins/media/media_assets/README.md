# Workspace media library

Explicit runtime `assets_plugin(SQLiteAssetStore(database, workspace, quota_bytes=...))` requires `media.processing.v1` and provides `media.assets.v1`. The host retains database ownership and closes it after the host. Optional `MediaAssetsPlugin` adds tools; YAML accepts only enabled, with explicit media_assets_read/write capability grants.

Import copies a workspace file, records SHA-256, streams, byte size, provenance, license and tags. Read/search expose retained metadata; update uses an expected revision and only edits name, tags, license or archive state. Original files are never modified. Quota includes archived files. `pin(owner, asset_ids)` protects historical references; the host alone may release pins and purge archived unreferenced library-owned files. No network downloader, credential store or user-account database is embedded.

Public host exports: ASSETS, AssetImport, AssetLibraryPort, AssetRecord, MediaAssetsPlugin, SQLiteAssetStore, assets_plugin. Missing files, invalid media, stale writes, storage limits and database failures propagate. One writing host owns each database. Use separate databases and roots for each application. Runtime shutdown stops imports without closing host resources.

Import copies a workspace file; external upload/download is a host responsibility. Retention pins are explicit, not automatically inferred from project databases. The host must pin every retained project revision before granting purge access. Purge is host-only: archive first, release owners deliberately, then purge. An interrupted purge leaves a `.purge-*` file for host reconciliation; no automatic orphan deletion occurs. See [library acceptance](../../../../tests/video_workstation/test_library_and_edits.py).

Registration metadata and interface dependencies are owned by [manifest.json](manifest.json).

Local imports copy in 1 MiB chunks and yield between chunks. Cancellation or host shutdown stops copying, removes the unfinished owned file and leaves no asset record; the original remains intact. No detached copy thread continues after stop.
