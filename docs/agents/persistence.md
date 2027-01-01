# Persistence implementation and qualification

Dual Type Checker is the first production feature to query the read-only native catalog. It uses `PokemonReferenceQueries` with `PersistenceStores.nativeCatalog` to find matching forms. For detail navigation, it resolves the selected form in the receiving Core Data catalog using its game and semantic identity. If the match is missing or ambiguous, show the destination error instead of opening another record.

Unmigrated app and widget queries still use Core Data. The writable user store, Teams, preferences and purchases keep their existing owners. Issue #61 owns the writable caught-store cutover. The original loader remains the independent semantic baseline. Preserve the game identity of each referenced machine, both numbered evolution conditions and form-family membership. Use the accepted issue, its assurance contract, the applicable Point-Free skills and the selected library version's documentation. [Persistence ADR](../adr/0009-sqlitedata-persistence.md) · [Feature guide](feature-architecture.md) · [Published issue dependencies](https://github.com/danielbyon/PikaDex/issues/58#issuecomment-7600564387)

## Schema, queries and fixtures

1. Define versioned explicit SQL migrations and `@Table` value types together. Preserve any migration that may have shipped. Use `DatabaseMigrator` and GRDB where the operation needs them. Express filters, sorting, joins and aggregates in StructuredQueries. For scoped `#sql`, interpolate typed columns and return the projection the caller needs. Check constraints, indexes, supported SQLite features and semantic mappings with real queries. Avoid duplicating DataStore or QueryFilter in a new generic wrapper.
2. Close the generated catalog writer and open the exact pair read-only. `PersistenceBootstrap` validates the descriptor and both artifacts before exposing `PersistenceStores.nativeCatalog` through the `nativeCatalogDatabase` dependency. The app opens the pair before writable user data. A missing or invalid pair fails persistence initialization, and the live dependency must not replace it with an empty reader. Tests and previews receive independent schema-valid stores. Bind both catalog digests to the same validated generation and shared inputs. Qualify observation lifetimes, cancellation, retained values and stale responses at the feature boundary. Keep one owner for each writable value. [Native catalog reader](../../Modules/PokedexCore/Persistence/NativeCatalogReader.swift)
3. Use independent connections and explicit seeds when exercising schema or database behavior. Share immutable values where useful. Static view fixtures may use a controlled client and fresh state when no database contract is under test. Reject unexpected live access. Limit destructive schema erasure to proven disposable stores. For generated catalogs and migration use the generated file or a representative shipped legacy fixture.
4. Across formats, resolve a stable reference in the receiving catalog. In particular, resolve an ability by name and verify the destination title and associated Pokémon when the same numeric index means different abilities. Treat an ambiguous or missing match explicitly. Catalog-local IDs cannot identify a Caught Record. Resolve the species and dataset from original saved values and validated historical mappings before deduplication. Retain unresolved references and the mixed-origin 917 cases described in the ADR. #61 must choose a stable single-column logical identity compatible with the selected library's synchronization constraints. A random primary key and a separate unique constraint cannot provide it. Teams, preferences and purchases keep their own authorities. Synchronization and Teams consolidation require the future CloudKit design.

5. Snapshot the fresh schema of each first-party native SQLite store independently. Today, `PokemonReference.sqlite` is the only GRDB/SQLiteData-managed store. `Pokedex` and `UserData` remain Core Data stores, and team data uses app-group `UserDefaults` with JSON. Do not inspect Core Data's private SQLite files or treat a team JSON snapshot as a database schema. #61 owns the future caught-store migration and its import and recovery evidence.

   Use GRDBSnapshotTesting 0.4.2 in the macOS `DatabasePipelineTests` target. For an empty catalog migrated with the production migrator, `.dumpContent()` records first-party schema definitions and table contents in one readable baseline:

   ```swift
   try writer.read { db in
     XCTAssertEqual(try migrator.appliedIdentifiers(db), [
       NativeCatalogSchema.migrationV1,
       NativeCatalogSchema.migrationV2,
       NativeCatalogSchema.migrationV3,
     ])
   }
   assertSnapshot(of: writer, as: .dumpContent(), named: "empty-v3-catalog-schema", record: .never)
   ```

   Keep the database empty when the snapshot is meant to describe schema. The dump includes table definitions, constraints, indexes, triggers and views, but omits SQLite and GRDB internal objects. It does not replace migration-history, typed-query, exhaustive catalog, failure or exact-byte checks. Its SQL literal formatter can lose bytes after an embedded NUL, so keep direct byte assertions where the value's bytes matter.

   Keep `testReaderRejectsMissingUnknownAndReorderedMigrations` as a separate migration-history check. The dump omits `grdb_` objects. The [production move readback](../../Scripts/DatabasePipeline/MoveReferenceReadback.swift) keeps National and Sword Ice Beam lookups at index 406 separate, with distinct expected arrays in [`typed-reads.json`](../../Scripts/DataPipeline/MoveReferenceBaseline/typed-reads.json). Retain the direct wrong-game, ordering, tie and row-frequency assertions alongside that readback.

   Decide migration obligations from releases and explicit compatibility promises. A migration's existence alone does not make every intermediate populated schema a supported start. Run the production migrator for each supported populated on-disk start and verify both the resulting schema and preserved application data. Keep populated v1 and v2 regeneration guards covered; v2 must retain its data and must not apply v3 when rejected. The empty v2-to-v3 path still gets a complete fresh-schema comparison.

## Catalog verification

1. Record the pinned reviewed inputs, transformation semantics, relationships, exclusions and validation claims for each family. Before changing a shared transformation, freeze the original legacy loader's semantic output and diagnostic findings with source, inputs, tool, model and artifact identities. Use the same frozen evidence for later issues only where inputs and projection coverage match. An intentional content change requires a reviewed disposition.
2. Generate native rows directly from reviewed inputs. Share the limited mapping code the formats need. Compare both affected legacy and native outputs separately to the frozen baseline. Check stable keys, ordered forms, relationship destinations and roles, per-game values, duplicate or missing records, and materialized typed reads. Check physical schema identity and exact closed-file identity separately. Include the reviewed Doduo Blueberry number 1. Preserve all legacy gates and the input-specific meaning of historical findings.
3. Compare finding identities, severities and meaningful occurrence counts in both directions. Require an explanation for additions, changed counts, severity changes and disappearances. Include a case where a warning disappears while all semantic rows still match. Verify legacy ability lookup indexes within their own format. Each ability needs a unique nonnegative index, including zero. Each populated primary, secondary or hidden form slot must resolve to its named ability. Every absent slot must contain `-1`. Numeric indexes can differ between catalogs. Exercise the production reverse lookup against the generated legacy file and compare the ordered form results to the native typed read. [#71 qualification obligations](https://github.com/danielbyon/PikaDex/issues/71#issuecomment-7605886541)
4. After fresh legacy generation or exact cache validation, run the full native schema and integrity checks, both frozen-baseline comparisons, finding reconciliation and typed readback. On a cache hit, copy the accepted native file into isolated scratch and repeat those checks without regenerating it. An accepted hit may lack normalized inputs, so normalize the reviewed sources in owned scratch when needed. A native failure must stop canonical verification on either path and prevent cache save and app handoff. Bind the baseline, report and artifact identities to the run. Keep the partial file out of app resources, installation and the complete-catalog cache, including if it is renamed `Pokedex.sqlite`. [Pipeline commands and artifact scope](../../Scripts/DataPipeline/README.md#native-pokémon-reference-candidate)
5. For complete coexistence in #73, track each consumer, use format-specific cache keys and bind both exact digests to one validated generation and shared input identity. Preserve safe paths, closed standalone files, sidecar checks, locks, effective environment, reviewed inputs, immutable exact keys and uncached final verification. Exercise interruption at promotion or selection and reject an old/new mixture before packaging. Retire old resources and checks only after sufficient replacement evidence and approval. [Cache decision](../adr/0007-ci-catalog-cache.md)

The following table records the consumer boundary at the end of #73, before the checker migration in #59.

| Resource or consumer | Owner after #73 |
| --- | --- |
| `Pokedex.sqlite` | Complete Core Data catalog for existing app and widget features |
| `PokemonReference.sqlite` | Complete fifteen-family native catalog, opened read-only through the app dependency |
| `CatalogPair.json` | Shared generation, input identity, format and digest binding for both catalog files |
| Writable user-data store | Personal-data authority; no authority change in #73 |
| First native production query | #59, after its own feature qualification |
| Writable caught-store migration | #61, with its own import and recovery qualification |

Q12 preserves the current supported-platform compatibility and canonical build/test gates. Separate macOS or Catalyst installed-app campaigns remain outside scope. Q09 uses controlled L2 tests of the first-party catalog selector and provisioner; the mixed-pair negative case needs no full-catalog generation or hosted campaign. Q14 reads required suites, schemes, platforms and plan names from [the canonical registry](../../Scripts/release-verification-suites.json); checked-in iOS test plans define target selection, and Xcode owns participation.

## Caught-store cutover and failure handling

Use supported read-only Core Data APIs for the importer. Validate nullable raw legacy attributes and game conversions before calling accessors that force-unwrap names, forms or game values. Test a bounded set of malformed fields at the import boundary. Import into a distinct app-group database in a transaction, reconcile duplicates, conflicts and unresolved records, then verify and commit the durable outcome before purging any source file. Define how to resume interruptions at commit, outcome recording and purge. File absence alone cannot establish completed cutover.

Separate catalog-only bootstrap from legacy user-store access before cutover. Check root composition, static dependencies, previews and remaining legacy screens. After purge and a new native catch, cold-relaunch into one such screen. The legacy file family must stay absent and the new catch must survive. After failed-import recovery, the preserved source is only for recovery. [Approved cutover and recovery decisions](https://github.com/danielbyon/PikaDex/issues/58#issuecomment-7600472530)

| Condition | Required behavior |
| --- | --- |
| Fresh install with accessible locations, no legacy source and no prior native authority | Initialize normally. Verify that the first catch survives reopen. |
| Indeterminate open failure or previously initialized storage missing | Block, preserve available stores and establish the underlying cause. |
| Successful initial import | Verify the data and commit the durable cutover. Close and purge only the exact legacy file family and sidecars. |
| Confirmed non-storage failure of the initial import | Make one bounded attempt to initialize an empty active caught store. Retain the failed legacy source. Commit a distinct recovery outcome and pending user notice together. |
| Interruption before the recovery notice appears | Present the pending notice on relaunch. Preserve subsequent catches and the failed source without another reset or import. |
| Protected data or access temporarily unavailable | Preserve data and show an appropriate blocking or retry state. |
| Recovery initialization fails | Stop with a blocking error and preserve recoverable data. Apply the disk-full policy if the cause is confirmed. |
| Ordinary post-cutover failure | Preserve committed data. An automatic reset or stale reimport would discard later writes. |
| Confirmed insufficient storage on first open (eager or lazy) or later write | Abort, freeze mutations and show an actionable blocking alert. Warn that pending edits may not save. After acknowledgment, allow one bounded best-effort settlement of the latest already-submitted team snapshot through the existing serial writer when safe, then terminate. Preserve committed data and the required legacy source. |

Use structured SQLite or filesystem errors and their underlying causes. A bare `SQLITE_IOERR_SHMSIZE`, a free-space estimate or an error message alone cannot confirm insufficient storage. Isolate termination behind a controlled dependency so tests can exercise the blocking state, actual alert configuration and acknowledgment callback, settlement and exit order without killing the test host. Verify the production wiring. Keep record contents and sensitive paths out of user-facing diagnostics. Neither termination callbacks nor asynchronous UserDefaults writes guarantee durability. Ordinary navigation and background write contracts still apply. [SQLite result codes](https://www.sqlite.org/rescode.html#ioerr_shmsize) · [UserDefaults](https://developer.apple.com/documentation/foundation/userdefaults)

## Qualification and measurements

Use temporary on-disk stores for reopen, migration and purge, including a representative legacy store with committed WAL content. Inject errors at first-party boundaries where that establishes the claim. Focus on PikaDex's queries, mapping, app composition and recovery. Exhaustive corruption, physical disk exhaustion and independent qualification of SQLite transactions or OS behavior are outside this migration.

Exercise the production startup decision and later write-failure path with controlled errors. Verify suppression of normal content, mutation freeze, actionable warning, acknowledgment, one bounded settlement attempt when applicable, exactly-once termination through an isolated dependency, and recovery on a clean start. Preserve already committed data. Do not require native alert pixels, dismissal gestures, real disk exhaustion or termination of the test process. Trust documented system behavior. Test the actual application response.

Catalog preparation uses the existing macOS `DatabasePipelineTests` XCTest target. Run the built bundle under network denial and require a successful, nonempty XCTest aggregate with no reported skips or failures. For iOS suites, the canonical registry defines suite, scheme, platform and plan; checked-in iOS test plans define target selection and Xcode owns participation. Require command success and a fresh readable nonempty result bundle with a Passed native summary, positive executed-test count, zero failures and zero skips. Preserve the canonical suite registry, Python execution with zero skips, pinned dependencies, network isolation and retained evidence. Use the approved qualification matrix before retiring or reclassifying a check. [Canonical suite registry](../../Scripts/release-verification-suites.json)

For comparisons, record workload, input identity, toolchain, machine, file sizes and candidate revisions. Time generation, validation, representative reads with equivalent materialization, and app startup separately. Label full legacy and partial native workloads. Record relevant memory and catalog/application size. Measure writes and import when their owning slice introduces them. Use ordinary runs where sufficient, distinguish measured values from estimates, and investigate material regressions. There is no recurring benchmark or numerical performance target.
