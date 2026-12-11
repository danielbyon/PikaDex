# CI cache for the generated catalog

Status: Accepted, 2026-11-26.

**Amended 2026-12-10.** The current full-catalog cache serves the legacy Core Data file. A validated exact hit and fresh generation must each be followed by the scoped native checks in [#71](https://github.com/danielbyon/PikaDex/issues/71) and [#72](https://github.com/danielbyon/PikaDex/issues/72). A partial artifact is ineligible for complete-catalog caching or packaging. Each format needs its own identity and fresh offline validation. Preserve safe path and sidecar handling, rejection and handoff evidence, immutable exact keys, uncached local verification, forced regeneration and uncached shipping verification. [Persistence decision](0009-sqlitedata-persistence.md)

When the replacement qualifies, update the concrete fingerprint inventory and key version to cover the native schema/migrations, table mappings, transformation, generation and validation sources, dependency lock, pinned reviewed inputs and finite effective build settings. In complete coexistence, bind both exact artifact digests to one validated generation and shared input identity. Reject partial or mixed generations before packaging. Record retirement of obsolete format keys and payloads without overwriting keys or changing historical results. [#73](https://github.com/danielbyon/PikaDex/issues/73) owns complete-catalog coexistence. The four suites listed below were the original inventory. The [current registry](../../Scripts/release-verification-suites.json) governs qualification until an approved change replaces its evidence.

This decision adds an exact-key CI cache for the source-generated SQLite
catalog. It does not change the catalog's source of truth or the final shipping
verification contract.

## Decision

1. Reviewed source inputs and the compiled Pokedex Core Data model remain the
   authority for the catalog. A cache entry is only a reusable candidate.
2. CI computes a versioned `pikadex-catalog-v1-<sha256>` fingerprint before
   checking out the external crawler or resolving Swift packages. It covers the
   tracked generation sources, generation scripts, project configuration and
   relevant schemes, the pipeline manifest, crawler pin, canonical package
   lock, complete Pokedex model bundle, manifest-derived input identities, and
   effective generation scalars.
3. The scalar inventory is finite. It includes Xcode, Swift, and Python
   versions; macOS version and build; macOS SDK version and build; architecture;
   pipeline configuration; the explicit tool-preparation and offline command
   settings; and the allowlisted `ARCHS`, `SDKROOT`, `SWIFT_VERSION`,
   `ONLY_ACTIVE_ARCH`, `MACOSX_DEPLOYMENT_TARGET`, and
   `IPHONEOS_DEPLOYMENT_TARGET` values. CI records these values before
   provisioning and observes them again at the app-stage handoff. The
   fingerprint does not hash complete resolved Xcode build-setting maps, the
   checkout commit, simulator identity, unrelated artwork, app-only resources,
   tests, or documentation.
4. GitHub Actions restores only the exact fingerprint key. There are no
   fallback restore keys. The stable payload path is
   `build/ci-catalog-cache/payload`; the payload contains a standalone SQLite
   candidate and minimal generation metadata, without SQLite sidecars.
5. A restored candidate is accepted only after current reviewed-input
   preflight, model and integrity checks, and fresh offline validation. The
   validation report and its companion evidence must agree on the candidate
   digest, byte count, semantic digest, and report digest and size. Rejected
   candidate reports are kept under their own evidence directory; fresh
   generation produces its reports separately. `DatabaseLoader` runs on a
   cache miss or a recoverable candidate rejection, but not on an accepted hit.
   Source drift and required infrastructure failures stop verification instead
   of being treated as cache rejection.
6. Cache inspection, copying, and staging reject unsafe ownership, paths,
   links, file types, permissions, sidecars, and candidate changes. Cache
   action failures may fall back to source verification. A successful native
   cache-save step is not proof that GitHub published the key; publication
   evidence is classified separately.
7. CI runs fingerprint, catalog, and app verification as stages bound to the
   same workflow run, attempt, and workflow definition SHA and ref. Before app
   verification, every catalog prerequisite gate must have a complete passing
   record. The runner rechecks candidate digest, size, regular-file identity,
   closed state, and SQLite sidecars, along with the source database, package
   locks, simulator destination, suite inventory, and stage handoff. Cache
   saving occurs after catalog verification and before app build or simulator
   execution. Failure finalization runs even when an earlier stage or the app
   job step fails.
8. The local `Scripts/pokedex-release-verification` command remains uncached.
   The `force_database_regeneration` workflow input, default `false`, skips both
   cache actions and performs fresh catalog verification.
9. CI preserves the four canonical suites: `Modules`, `PokedexTests`,
   `PokedexConcurrencyTests`, and `DatabasePipelineTests`. A cached CI pass does
   not replace the required uncached qualification of the final shipping
   candidate.

## Context

Catalog generation repeats across CI runs even when the tracked inputs,
compiled model, toolchain, and package lock are unchanged. An exact-key cache
can reuse the SQLite bytes while preserving current source checks and
validation. The cache is an optimization: it cannot approve source drift or
make an old validation report current.

Fingerprinting must work before crawler provisioning and package resolution.
Complete resolved build-setting output may contain machine- or
invocation-specific values, so the key uses the project files plus a finite
set of observed generation scalars. The tracked source inventory is limited to
`DatabaseLoader/`, `DatabaseValidator/`, `Scripts/DatabasePipeline/`,
`Scripts/DatabasePipelineSupport/`, and `Modules/PokedexCore/`, selecting Swift
files and excluding test and DocC paths. The full
`Modules/PokedexCore/Persistence/Pokedex.xcdatamodeld/` bundle is included,
along with explicitly listed project, scheme, pipeline, manifest, pin, and
lock files. Unrelated artwork, the UserData model, and app-only resources do
not affect the key.

GitHub cache entries are immutable by key. When an exact key is reported but
its payload is rejected or inconsistent, CI regenerates the candidate and
does not attempt to overwrite that same key. This keeps a bad entry from being
mistaken for a newly published valid one. A later fingerprint change creates a
different key.

## Consequences

1. The CI cache reduces repeated catalog generation when an exact entry passes
   current validation. Crawler checkout, pinned tool preparation, reviewed
   input checks, candidate validation, and the canonical app suites still run.
2. Cache restore, candidate acceptance, save eligibility, and publication
   evidence are separate outcomes. Workflow reports must retain the exact key,
   candidate digest and size, run and attempt, tested source revision, workflow
   definition SHA and ref, and available cache-action logs.
3. The cache does not change production application behavior, catalog schema,
   reviewed source data, crawler acquisition policy, local verifier behavior,
   or the canonical test suites.
