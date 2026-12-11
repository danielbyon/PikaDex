## Agent skills

### Issue tracker

Issues and specs live in GitHub Issues for `danielbyon/PikaDex`; use the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Use `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, and `wontfix`. See `docs/agents/triage-labels.md`.

### Domain docs

This is a single-context repo. See `docs/agents/domain.md`.

### Feature architecture and qualification

For stateful features, navigation, dependency composition, previews/snapshots and test retirement, read [docs/agents/feature-architecture.md](docs/agents/feature-architecture.md) and the applicable issue/assurance contract.

### Persistence

For catalog generation/validation, SQLiteData schema or queries, database bootstrap, legacy user-store import, error recovery and storage-backed fixtures, read [docs/agents/persistence.md](docs/agents/persistence.md) and its linked ADR.
