# Repository readiness and release boundaries

Reviewed against the local checkout on 2026-11-30. This replaces the stale 2026-05-18 readiness snapshot;
it is not a release approval or a fresh test-run report.

The repository contains Apache-2.0 `LICENSE`, `NOTICE`, contribution and security policies, a code of conduct,
a changelog, examples, and interface documentation. There is no `.github` workflow directory in this checkout;
CI, security scanning, issue templates and publishing automation must not be inferred from this document.
Remote repository settings and package-index publisher configuration have not been verified here.

The working version is **3.4.0 (unreleased)**. Durable A2A tasks, plugin declarations, file-change receipts and
host compaction operations are documented from the local source. Install the checkout to test them;
do not assume the currently published package contains them.

Quality gates are defined by `pyproject.toml`, `Makefile` and
[ENGINE_DEVELOPMENT_RULES.md](../ENGINE_DEVELOPMENT_RULES.md): Ruff lint/format, mypy,
full-suite coverage of at least 95%, and core coverage of at least 98%.
Recorded checks in the [release checklist](RELEASE_CHECKLIST.md) apply to their dated source or wheel snapshots,
not automatically to later edits or all Python versions.

The engine supplies memory/SQLite task stores and file task artifacts. Production identity, process isolation,
external-effect reconciliation, business verifiers and deployment-specific storage remain host responsibilities.
Deterministic protocol checks and limited real-model smoke runs do not establish general semantic correctness,
zero information loss, or production cross-machine readiness.

Before tagging or uploading, complete the [release checklist](RELEASE_CHECKLIST.md), including isolated package
installation, the Python version matrix, dependency/secret audits and host acceptance. No release is authorized
by this status page.
