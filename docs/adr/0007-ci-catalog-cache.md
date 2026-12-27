# CI cache for the generated catalog

Status: Accepted, 2026-11-26.

**Amended 2026-12-12.** CI now fingerprints and caches the complete legacy/native pair under a format-specific key. Every accepted pair still undergoes fresh offline verification against the unchanged baseline. The cache payload binds both files, the pair descriptor, the semantic report and pair-validation evidence. Incomplete or mixed generations are rejected before app handoff. Local release verification remains uncached, and final shipping-candidate qualification remains a separate gate. [Persistence decision](0009-sqlitedata-persistence.md)

The pair key covers the native schema and migrations, table mappings, transformation and validation sources, the independent projection companions, dependency lock, reviewed inputs, project configuration and finite toolchain scalars. The `legacy` key and its payload format remain available for exact legacy-only use; the CI catalog path requests `pair`. Each key is immutable and identifies one artifact format. The [canonical suite registry](../../Scripts/release-verification-suites.json) defines required suites, schemes, platforms and plan names; checked-in iOS test plans define target selection, and Xcode owns participation.

This decision adds an exact-key CI cache for source-generated SQLite catalog
artifacts. The cache does not change the reviewed inputs or final shipping
verification contract.

## Decision

1. Reviewed source inputs remain the catalog authority. The Core Data model
   defines the legacy schema, and the versioned SQLiteData migrations define
   the native schema. A cache entry is only a reusable candidate.
2. CI computes a versioned `pikadex-catalog-pair-v1-<sha256>` fingerprint before
   checking out the external crawler or resolving Swift packages. It covers the
   tracked generation sources, generation scripts, project configuration and
   relevant schemes, all frozen projection manifests and definitions, the
   pipeline manifest, crawler pin, canonical package lock, complete Pokedex
   model bundle, manifest-derived input identities, and effective generation
   scalars. A legacy-only key uses the separate `pikadex-catalog-v1-<sha256>`
   prefix.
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
   `build/ci-catalog-cache/payload`; a pair payload contains `Pokedex.sqlite`,
   `PokemonReference.sqlite`, `CatalogPair.json`, `verification.json`,
   `pair-validation.json` and `metadata.json`. It contains no SQLite sidecars.
5. A restored pair is accepted only after current reviewed-input preflight,
   format and integrity checks, and fresh offline semantic verification. The
   descriptor binds exact hashes and sizes to a shared input identity and
   generation. The validation record binds the report and each pair-input
   section. The cache inspector checks the report's passing state, pair identity
   and canonical section digests. Rejected-candidate reports remain in their
   own evidence directory. Fresh verification writes separate reports. A cache
   hit skips the two writers only after pair-byte inspection; it does not skip
   the current native semantic gate. Source drift and required infrastructure
   failures stop verification instead of becoming cache rejections.
6. Cache inspection, copying, and staging reject unsafe ownership, paths,
   links, file types, permissions, sidecars, and candidate changes. Cache
   action failures may fall back to source verification. A successful native
   cache-save step is not proof that GitHub published the key; publication
   evidence is classified separately.
7. CI runs fingerprint, catalog and app verification as stages bound to the
   same workflow run, attempt and workflow definition SHA and ref. Before app
   verification, every catalog prerequisite gate must have a complete passing
   record. The handoff binds both artifact hashes, sizes and generation to the
   cache key and current run. The runner rechecks the files, pair descriptor,
   closed state and SQLite sidecars, along with the source database, package
   locks, simulator destination, canonical suite registry and stage handoff.
   Cache saving occurs after catalog verification and before app build or
   simulator execution. Failure finalization runs even when an earlier stage
   or the app job step fails.
8. The local `Scripts/pokedex-release-verification` command remains uncached.
   The `force_database_regeneration` workflow input, default `false`, skips both
   cache actions and performs fresh catalog verification.
9. CI uses the required suite names, schemes, platforms and native test plans
   in the canonical JSON registry. For iOS suites, the registry selects the
   suite, scheme, platform and plan; the checked-in `.xctestplan` owns target
   selection and participation. Each command must succeed and yield a fresh,
   readable, nonempty result bundle with a Passed native summary, a positive
   count, zero failures and zero skips. Finalization checks artifact presence;
   app-stage validation checks native readability and summary validity. The
   macOS database suite remains separate. A cached CI pass does not
   replace uncached final shipping-candidate qualification.

## Context

Catalog generation repeats across CI runs even when reviewed inputs, schemas,
toolchain and package lock are unchanged. An exact pair key can reuse the
closed files while current input checks, report binding and semantic
verification still run.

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

1. The CI cache reduces repeated catalog generation when an exact pair passes
   current validation. Crawler checkout, pinned tool preparation, reviewed
   input checks, pair verification and the canonical app suites still run.
2. Cache restore, candidate acceptance, save eligibility, and publication
   evidence are separate outcomes. Workflow reports must retain the exact key,
   candidate digest and size, run and attempt, tested source revision, workflow
   definition SHA and ref, and available cache-action logs.
3. The cache does not change production query ownership, catalog schema,
   reviewed source data, crawler acquisition policy, local verifier behavior,
   or the canonical suite registry.
