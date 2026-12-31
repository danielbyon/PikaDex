# PikaDex

## Swift formatting

Select Xcode and run `make bootstrap` from the primary checkout or a linked
worktree that contains this migration. Git shares hooks across worktrees,
so wait until other writers are idle before installing. Bootstrap installs
`git-format-staged` through Homebrew if missing and adds a pre-commit hook
alongside the existing TokenSave hooks. It leaves custom hook paths and
existing hooks alone.

The hook skips older branches only when both `HEAD` and the index lack
`.swift-format`, `Scripts/swift-format` and `Scripts/bootstrap-swift-format`.
If you maintain a custom pre-commit hook, integrate the guarded entry from
[`Scripts/bootstrap-swift-format`](Scripts/bootstrap-swift-format) and
propagate failures.

Use `make format` to rewrite tracked Swift files in place and `make lint` to
check them without editing. Stage new files to include them. Both commands
use Xcode's `xcrun swift-format` and the root `.swift-format`. CI uses Xcode
27.2 (27B52). The older `.swiftformat` belongs to a different tool.
[The source list](Scripts/swift-format) excludes SwiftGen output, UI automation,
dependencies, build caches and the frozen move baseline's `CaptureReads.swift`.
The baseline manifest checks that file's exact bytes.

Stage your changes with `git add` or `git add -p`, then run plain `git commit`.
The hook checks that `.swift-format` and `Scripts/swift-format` match the index,
formats staged Swift, checks those blobs and runs strict lint on the working
tree. An unstaged violation can block the commit. A failed hook can leave
formatting staged, and a patch warning means the working copy may still
need formatting. Inspect both `git diff --cached` and `git diff`, reconcile
the changes and stage only the intended hunks before retrying.

## Production source layout

The production application target is `Pokedex`, which produces `PikaDex.app`.

`Modules/` is the authoritative source tree for the reusable `PokedexCore`, `PokedexUI`, `DesignSystem`, and `PokedexResources` modules. Production feature code that is compiled directly into the application remains under `Pokedex/Feature`.

`PokedexPackages` was removed because it was not consumed by the Xcode project and contained divergent copies of the production modules and features. The Xcode targets compile the authoritative implementations directly from `Modules/`.

## Database datasets and released games

`Game` is the stable identifier stored in generated database rows. Its raw
value and `databaseIndex` are persistence contracts and must not be inferred
from declaration order. `Game.national` is an aggregate dataset with its own
generated rows; queries pass `.national` directly instead of combining rows at
runtime.

`Game.bitwiseValue` is also a stable persisted StoreKit and domain identifier.
Its implementation belongs to `PokedexCore` so the application, widgets,
intents, StoreKit code, and tests consume one shared contract.

Released-game titles, generations, release groups, selector order, and
mechanics live in the `Game.releasedGameMetadata` catalog. National has no
released-game metadata. Dataset section availability is a separate policy so
National can expose authoritative aggregate rows without claiming mechanics.

Database order, selector order, and release recency are deliberately distinct:

1. `databaseIndex` and `Comparable` use stable database identity order.
2. `selectableGames` preserves the National-first selector order.
3. `releaseGroup` represents recency and allows paired releases to share a
   group; `latestReleasedGames` therefore contains both Scarlet and Violet.
4. `defaultReleasedGame` is explicit product policy and is not inferred from
   release recency.

The production build is verified with:

```sh
rtk xcodebuild build \
  -project Pokedex.xcodeproj \
  -scheme Pokedex \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro'
```

An earlier packaging check used an unsigned generic iOS archive. The migration's shipping archive and export require their own candidate-bound inspection in [#28](https://github.com/danielbyon/PikaDex/issues/28).

## Release verification

Run uncached local verification from the checkout. Choose a fresh external build root for each run to retain earlier evidence and keep the pinned crawler checkout separate from PikaDex. [Workspace requirement (#57)](https://github.com/danielbyon/PikaDex/issues/57)

```sh
scratch=$(cd "${TMPDIR:-/tmp}" && pwd -P) &&
  run_root=$(mktemp -d "$scratch/pokedex-release-verification.XXXXXXXX") &&
  PIKADEX_RELEASE_BUILD_ROOT="$run_root" Scripts/pokedex-release-verification
```

The local runner checks out the crawler revision recorded in
`Scripts/DataPipeline/crawler-source.json`, verifies all 69 reviewed inputs,
and prepares Swift packages from `Scripts/DataPipeline/Package.resolved`.
Crawler and package provisioning may use the network. Catalog generation and
validation run through `Scripts/run-with-network-denied` and write a candidate
under the build root without installing it in the checkout.

The app installs one catalog at
`PikaDex.app/Frameworks/PokedexCore.framework/Pokedex.sqlite`. The team widget
and intent handler load PokedexCore from the containing app through
`@executable_path/../../Frameworks`. The verifier checks both binaries in the
built app for the framework link and search path. It rejects duplicate catalog
files or a nested PokedexCore framework and records the linkage in
`provenance.json` under `packagedExtensions`. This check covers the build product
only.

CI uses the staged runner in `Scripts/ci_catalog_verification.py`. Its prepare
stage fingerprints tracked generation sources, the catalog model, pinned
configuration, and a finite set of toolchain scalars before crawler checkout
or package provisioning. The scalars include Python, Xcode, and Swift versions;
macOS and SDK versions and builds; and the architecture. The workflow restores
only the matching exact key at `build/ci-catalog-cache/payload`.

A cache hit still checks current reviewed inputs and the model, then runs fresh
offline candidate validation. The validation report and companion evidence
must agree on candidate digest, size, and semantic digest. Cached manifest and
crawler revisions must match current fingerprint inputs. The producing source
commit and workflow identity remain provenance fields; fresh validation is the
evidence for the candidate itself. `DatabaseLoader` runs on a miss or
recoverable rejection and is skipped only after an accepted hit. Rejected
candidate reports are kept in `reports/rejected-cache-candidate`; fresh
generation reports are kept in `reports/pipeline`.

After fresh legacy generation or fresh validation of an exact cache hit, the verifier runs `Scripts/pokedex-data-pipeline verify-pokemon-reference`. It compares both formats independently with the frozen baseline and queries the reopened native file. A failure on either path stops the run before cache save or app handoff. The partial Pokémon catalog has no production consumer. Its #71 qualification is pending. #73 owns the complete catalog and two-format publication. [Scoped command and evidence paths](Scripts/DataPipeline/README.md#native-pokémon-reference-candidate) · [Complete catalog and coexistence (#73)](https://github.com/danielbyon/PikaDex/issues/73)

Before app verification, the runner requires complete passing records for all
catalog prerequisite gates. Both stages are bound to the same workflow run,
attempt, workflow definition SHA, and workflow ref. It observes the toolchain
again and checks the candidate digest, size, device and inode, closed state,
and absence of SQLite sidecars. `force_database_regeneration` bypasses both
cache actions. A successful cache-save step does not prove that GitHub
published the key; see [ADR-0007](docs/adr/0007-ci-catalog-cache.md).

Build phases select the validated legacy candidate through
`PIKADEX_GENERATED_DATABASE_PATH`. Ordinary app builds use
`Modules/PokedexCore/Resources/Database/Pokedex.sqlite`. The native
`PokemonReference.sqlite` candidate is ineligible for this setting, the app
bundle and the complete-catalog cache.

The three simulator schemes run once each with `xcodebuild test`. The canonical
registry selects each suite, scheme, platform and plan. Its checked-in Debug
plans select five Modules bundles, the app and widget tests, and the concurrency
tests. Xcode owns target participation and execution; the verifier does not
guarantee per-bundle participation. Each configured iOS suite requires command
success and a fresh, readable, nonempty result bundle whose native summary is
Passed with a positive executed-test count, zero failures and zero skips. Logs
alone cannot establish a pass. Finalization checks artifact presence; app-stage
validation checks native readability and summary validity.

For `DatabasePipelineTests`, the runner builds the macOS arm64 bundle with
`xcodebuild build-for-testing`. It runs that bundle through
`Scripts/run-xctest-bundle-with-network-denied` so the test process cannot
reach the network. It retains the XCTest log and requires a successful exit
and a nonempty final aggregate with no reported failures or skips.

Each run records gate logs and statuses, suite results,
toolchain and simulator identities, source and package revisions, reviewed
input hashes, and candidate and packaged-catalog hashes. CI uploads the
verification evidence and xcresult bundles and exports, retaining available
partial evidence after failures. It excludes DerivedData, compiled products,
source copies, and generated SQLite candidates. The runner
reports disk exhaustion and unavailable Xcode or simulator infrastructure
separately from test failures and incomplete runs.

`PIKADEX_SIMULATOR_DESTINATION` overrides the default
`platform=iOS Simulator,name=iPhone 17,OS=27.0`. Use the external workspace
above for `PIKADEX_RELEASE_BUILD_ROOT`. The verifier compares the checkout
database and sidecar hashes before and after the run.

The [canonical suite registry](Scripts/release-verification-suites.json) includes
`Modules`, `PokedexTests`, `PokedexConcurrencyTests` and `DatabasePipelineTests`.
The [#85 qualification decision](https://github.com/danielbyon/PikaDex/issues/85#issuecomment-8082841102)
retires XCUITest execution. Keep the former test sources for reference only.
Do not run historical UI workflows or probes. Verify production behavior and
direct rendering under
the [feature qualification guide](docs/agents/feature-architecture.md).

## Reproducible database generation

To generate and install the production Core Data catalog, run

```sh
Scripts/pokedex-data-pipeline generate
```

Artwork is checked out as ordinary Git content. No Git LFS setup or separate
hydration step is required. Crawler scripts, artwork, and reviewed source data
are maintained in the public `danielbyon/PikaDexCrawlers` repository. Clone it
beside PikaDex at the revision recorded in
[`Scripts/DataPipeline/crawler-source.json`](Scripts/DataPipeline/crawler-source.json),
or set `PIKADEX_CRAWLERS_ROOT` to its checkout path. Generation maps the
manifest's existing `Crawlers/...` paths to that package while keeping the
normalized loader inputs unchanged. The generated database and its SQLite
sidecars are local files ignored by Git.

CI uses the cache-aware verification stages described above and in
[ADR-0007](docs/adr/0007-ci-catalog-cache.md). It does not install the generated
candidate into the checkout.

The local `Scripts/pokedex-data-pipeline generate` command prepares the pipeline
tools as needed, preflights the reviewed sources, generates and validates the
database, and safely installs the output.

The database is prepared through a hybrid crawler, manual Apple Numbers, and
tooling-only macOS workflow. The canonical automated boundary begins at
reviewed delimited exports and other explicitly pinned legacy loader inputs.
The offline command, versioned manifest, manual-workflow inventory, acquisition
policy, deterministic semantic comparison, report formats, and future-game
runbook are documented in
[`Scripts/DataPipeline/README.md`](Scripts/DataPipeline/README.md). Running
`Scripts/pokedex-data-pipeline verify` never invokes acquisition or installs a
database. It leaves reviewed inputs and model resources unchanged.

The authoritative module unit tests are verified with:

```sh
rtk xcodebuild test \
  -project Pokedex.xcodeproj \
  -scheme Modules \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro'
```

Reusable stat calculation, Team/PokéPaste formatting, and `Game` persisted-value
tests belong to `PokedexCoreTests` and run through `Modules`. `PokedexTests` is
a deliberately small hosted app test target containing only pure deep-link
tests. Its `PikaDex.app` host provides access to the app-owned URL seam without
launching the application or involving navigation, preferences, or production
database resources. Exact legacy-test dispositions are documented in
[`PokedexTests/README.md`](PokedexTests/README.md).

## Concurrency and dependency ownership

All 19 first-party Xcode targets use Swift 6 language mode in Debug and
Release. App-facing targets use iOS 26 as their minimum deployment target;
`PokedexResources` also retains macOS 14 support. The migration does not enable
default actor isolation; targeted actor annotations and `Sendable` conformances
express the ownership required by each API.

Main-actor isolation is limited to mutable UI owners:

1. `NavigationStore` owns navigation-path state.
2. `AppSettings` and `PurchasedProductState` publish persisted UI selections
   and purchase access.
3. `BattleAssistantViewModel`, `PokemonListViewModel`,
   `PokemonContentViewModel`, `PokemonDetailOrdering`, `TeamListViewModel`
   (including `Section`), `TeamMemberViewModel`, `TeamViewModel`, and
   `StoreViewModel` publish feature state consumed by SwiftUI.
4. `SheetState` publishes presentation state.
5. `WidgetAdapter` and `InAppReviewManager` coordinate UIKit application
   lifecycle events that must enter their frameworks on the main actor.

Services, Core Data wrappers, query types, storage types, and pure helpers are
not globally main-actor isolated. `TeamStore` instead isolates only cache
mutation, snapshots, publication, and lifecycle flushing. Its immutable
snapshots pass to a separate serial persistence writer. Replacing a debounce
cancels the prior work; explicit `flushPendingWrites()` is the guaranteed
lifecycle path, while teardown intentionally discards unflushed work and only
performs idempotent best-effort shutdown. App-group `UserDefaults` remains the
production persistence backend.

The application composition root owns `AppSettings` and
`PurchasedProductState` as `@StateObject` values. It creates the production
stores and `StoreClient` once, then passes those exact instances through
`withDependencies` while constructing the root hierarchy. SwiftUI may recreate
root view values, but it preserves the app-owned state-object storage, so the
composition wrapper keeps injecting the same observable identities rather than
creating dependency defaults or ordinary stored-property duplicates. Tests and
previews inject explicit instances. Dependency-backed previews use
`PreviewDependencyRoot`, which owns one dependency container per hierarchy and
creates fresh volatile team storage for every preview root. Team-storage tests
likewise create a new `VolatileTeamStorage` for each dependency context; no
mutable volatile storage is shared statically.

StoreKit product loading is owned entirely by a private serialized request
coordinator. Its active request, continuation, token generation, and teardown
state mutate on one serial executor. It clears active state before cancellation
or continuation resumption and ignores callbacks for replaced, cancelled, or
completed requests. Success returns products; StoreKit failure preserves the
original error; task cancellation, replacement, explicit teardown, and owner
release each record a distinct terminal reason and resume with
`CancellationError` exactly once. `StoreClient` uses
`withTaskCancellationHandler` so Swift-task cancellation also cancels the
underlying request. Its deinitializer synchronously delegates idempotent
shutdown to the coordinator and never captures `StoreClient` asynchronously.

`StoreViewModel` owns one refresh task. Starting a refresh cancels its
predecessor and advances an immutable generation. The task captures the client
and generation strongly but the view model weakly, so it cannot extend the
view-model lifetime. Cancellation is silent, and generation checks reject late
or non-cooperative results. Explicit Combine `.receive(on: .main)` scheduling
is retained wherever publisher delivery may originate off the main thread;
actor isolation does not change a publisher's scheduler.

Widget providers resolve the persisted game once per WidgetKit callback and
use that immutable snapshot throughout the callback. The retained loader exists
because a provider can serve multiple callbacks in one process; it must be
synchronous and safe on arbitrary threads. Fixed-width and one-decimal display
formatting, whole-number effectiveness labels, and integer editor input use
immutable `FormatStyle` values. The shared mutable height and mass formatters
are narrowly main-actor isolated. StoreKit currency and the settings copyright
year use local formatters on infrequent display paths.

Focused concurrency tests run independently of the legacy test target:

```sh
rtk xcodebuild test \
  -project Pokedex.xcodeproj \
  -scheme PokedexConcurrencyTests \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro'
```

The Xcode project declares the package dependencies. The pipeline uses the
reviewed [package lock](Scripts/DataPipeline/Package.resolved). The native
catalog work introduces SQLiteData in macOS pipeline tooling. Production
persistence stays on Core Data during preparation. [Migration decision](docs/adr/0009-sqlitedata-persistence.md)

## Core Data bootstrap

`PersistenceBootstrap.production()` is the canonical owner of Core Data store
construction. It loads the bundled read-only Pokédex catalog and the writable
`UserData.sqlite` store synchronously, and returns `PersistenceStores` only
after both stores are ready. Successful and failed production attempts are
cached so concurrent or repeated callers cannot create divergent containers
or trigger an implicit recovery attempt.

The catalog model and SQLite resource are resolved from `Bundle.pokedexCore`,
never from the application main bundle. `Pokedex.sqlite` is required. WAL and
shared-memory sidecars are validated when packaged but are not rejected solely
because they are absent; the read-only Core Data load and representative
National and released-game queries determine whether the available files are
usable. The generated database and any packaged sidecars are always opened
read-only.

Bootstrap failures preserve their failing stage, safe store configuration,
underlying error, and internal diagnostic URLs. Release-facing descriptions do
not include filesystem paths. `PokedexCore` returns these errors; only the
outer `PokedexApp` composition boundary terminates when production persistence
cannot be prepared.

Production view contexts deliberately preserve the previous effective
configuration: main-queue concurrency, the error merge policy, automatic
merging disabled, no undo manager, no transaction author, and registered-object
retention disabled. Persistent history and remote-change notifications are not
enabled.

Tests should use `makeInMemoryForTesting()` or
`makeTemporaryForTesting(directoryURL:)`. Both factories are uncached and
isolated from bundled production data. Catalog integration tests use the
uncached internal bundled-catalog factory, which opens the catalog read-only
and keeps user data in memory. Previews follow the same read-only catalog rule
and use in-memory user data.

## Core Data queries

`QueryFilter` implementations construct deterministic `NSFetchRequest` values
without accessing persistence or executing a fetch. `DataStore` is the single
execution boundary for one-shot fetches, saves, removals, and observed queries.
It performs Core Data work on the managed-object context queue and does not
resolve `PersistenceBootstrap` during ordinary query execution.

SwiftUI features use `@Query` as a thin wrapper around a fetched-results
controller. Its wrapped `QueryResults` value remains a random-access collection,
and its projected value remains a binding to the filter. `QueryResults.state`
reports `idle`, `loading`, `loaded`, or a stable `QueryFailure`. Loading and
failure retain the last successfully loaded rows; underlying persistence errors
remain diagnostic details rather than public view state.

An unchanged filter and managed-object context reuse the existing controller.
Changing the filter or context detaches the old delegate and creates a new
controller on the appropriate context queue. A new `DataStore` wrapper around
the same context therefore does not trigger a redundant fetch. Observed-query
batching and fault defaults are applied separately from one-shot requests so a
filter's explicit request settings remain authoritative.
