## Agent skills

### Swift formatting

Run `make bootstrap` from a migrated checkout only when other writers are idle.
Keep existing hooks intact. The shared pre-commit hook skips older checkouts.
Stage with `git add` or `git add -p` and use plain `git commit`. Run `make lint`
on the working tree. After a hook failure or patch warning, inspect
`git diff --cached` and `git diff` before restaging. See
[Swift formatting](README.md#swift-formatting) for setup and recovery.
Leave generated Swift and XCUITest sources untouched. Never run XCUITests.

### Issue tracker

Issues and specs live in GitHub Issues for `danielbyon/PikaDex`; use the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Use `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, and `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

This is a single-context repo. See `docs/agents/domain.md`.

### Feature architecture and qualification

Before planning, editing or reviewing work involving any Point-Free library, load `pfw` and the relevant library-specific skill.

For stateful features, navigation, dependency composition, previews/snapshots and test retirement, read [docs/agents/feature-architecture.md](docs/agents/feature-architecture.md) and the applicable issue/assurance contract.

### First snapshot recording

For database snapshots, follow the store inventory and selection guidance in [docs/agents/persistence.md](docs/agents/persistence.md). Keep migration history, typed results, failures and byte-sensitive values in direct assertions. Do not inspect Core Data's private SQLite files.

Preserve the raw evidence from the first run. Treat the expected missing-reference failure as a recording step only when a new assertion successfully writes its first baseline with explicit approval. Never replace an existing baseline automatically.

After recording, turn recording off if enabled. Immediately rerun the same test with recording disabled and report the rerun’s comparison result. Report any unrelated error, failure to write the reference or failed rerun as a failure.

### Persistence

For catalog generation/validation, SQLiteData schema or queries, database bootstrap, legacy user-store import, error recovery and storage-backed fixtures, read [docs/agents/persistence.md](docs/agents/persistence.md) and its linked ADR.
