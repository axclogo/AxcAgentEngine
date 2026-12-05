# Godot integration

`godot_plugin(executable, evidence_root)` publishes `GODOT` and requires `app.runtime.v1`. Supply a Godot 4.5+ editor executable explicitly; missing resources fail. inspect reads actual ProjectSettings/input actions/export presets; import_project imports resources and treats Godot ERROR/SCRIPT ERROR output as failure even on exit zero. run supports project or scene, headless or rendered, maximum 30 FPS and single-threaded scene mode. export supports debug/release/pack and a named export_presets.cfg preset; use a new output directory outside source. Platform templates, SDKs and signing are host resources. test supports frame waits, seed, action/key/mouse input, node-property equality, explicit project test hooks and screenshots. Headless screenshots are rejected; rendered tests use compatibility renderer at 640×360. Tests retain engine version, exact source hashes, checks, logs and snapshots outside source, and reject source mutation during the run. GDScript projects are the concrete integration; C# requires a host-supplied .NET editor and build environment. No GUI editor automation or implicit engine download occurs.

Package identity, entrypoint and interface declarations live in [manifest.json](manifest.json). No YAML or default bundle changes are required. Public host exports are explicit in [host.py](host.py).

Full composition and executable examples: [Game Studio](../game_studio/README.md). Regression and public host acceptance: `tests/game_studio/`.

Import before committing the source revision, retaining generated UID files. Screenshot hashes are rechecked by `evidence`; large logs retain stdout_path/stderr_path references. See Game Studio for godot_verifier/GODOT_RULE_SCHEMA integration.

[Godot example](../../../../examples/18_godot/README.md)
