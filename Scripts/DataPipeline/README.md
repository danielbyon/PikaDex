# Hybrid production-data pipeline

## 1. Trust boundary

PikaDex production data follows a hybrid workflow:

1. Python crawlers produce raw or partially structured staging material.
2. A maintainer reconciles, edits, joins, overrides, filters, sorts, and adds
   values manually in Apple Numbers documents.
3. A maintainer reviews and exports loader inputs. The repository stores these
   tables as UTF-8, tab-delimited `.tsv` files, although the workflow has
   sometimes been described as a CSV-export boundary.
4. Local tools verify the reviewed exports, create normalized copies, generate
   an isolated database candidate, and validate it. Semantic comparison with
   historical data requires an explicit baseline.
5. The canonical `generate` command installs the validated database at the
   local resource path. SQLite output stays local; the reviewed inputs and
   compiled model are the reproducible generation inputs.

Maintainers review crawler output in Numbers, apply the required manual
transformations, and export loader inputs. The automated pipeline starts from
those reviewed exports and does not perform that manual work. See
`MANUAL_WORKFLOW.md` for the crawler and workbook evidence, including gaps
that require maintainer input.

The existing loader still reads eleven legacy JSON files under
`Crawlers/Data`. The repository pins them as loader inputs, but does not
record whether manual reconciliation approved them. Their crawler-to-input
provenance remains an open blocker. The tools cannot regenerate these files or
update their hashes automatically.

## 2. Developer generation and CI catalog cache

### First-time checkout

Artwork is checked out as ordinary Git content. No Git LFS installation or
separate artwork hydration is required. To create the local catalog, run the
`generate` command below; it reads reviewed inputs from PikaDex and its pinned
PikaDexCrawlers checkout and does not fetch artwork or a precompiled database.

Crawler scripts, artwork, and the eleven reviewed JSON inputs live in the
public `danielbyon/PikaDexCrawlers` repository. Check out the revision pinned in
[`crawler-source.json`](crawler-source.json), normally beside the PikaDex
checkout. Set `PIKADEX_CRAWLERS_ROOT` or pass `--crawlers-root` when it lives
elsewhere. The manifest retains its reviewed `Crawlers/Data/...` names; the
pipeline reads those files from `PikaDexCrawlers/Data/...` and normalizes them
under the same logical paths for `DatabaseLoader`.

If the source checkout or its `Data/` directory is missing, the developer
command stops with setup instructions before generating a database. Updating
the source revision requires review of the external repository change. Changed
loader inputs also require checksum review and a matching manifest update.

CI computes its cache fingerprint before provisioning the crawler checkout or
Swift packages. The catalog stage then checks out the pinned crawler revision
and prepares pinned tools. An exact-key cache candidate still receives current
reviewed-input preflight, model checks, and fresh offline validation; only
`DatabaseLoader` is skipped on an accepted hit. A miss or recoverably rejected
candidate follows the source-verification path. The
`force_database_regeneration` workflow input skips both cache actions and uses
that path directly. Cache action success is recorded separately from evidence
that GitHub published the key.

Reports from a rejected cache candidate are retained under
`reports/rejected-cache-candidate`. Fresh generation writes its own reports
under `reports/pipeline`, so a rejected report cannot satisfy a generation
gate. The capture manifest records which reports were copied and which were
missing or unsafe.

### Generate

`generate` is the canonical developer entry point. It builds or refreshes the
tooling products, verifies reviewed inputs, creates normalized copies,
generates and validates a SQLite candidate, and safely installs it at
`Modules/PokedexCore/Resources/Database/Pokedex.sqlite`:

```sh
Scripts/pokedex-data-pipeline generate \
  --output-dir /absolute/path/outside-committed-resources
```

When `--output-dir` is omitted, artifacts go to
`build/data-pipeline-artifacts`. `Scripts/DataPipeline/Package.resolved` pins
the Swift packages used by Xcode. On a fresh checkout, `generate` seeds
Xcode's ignored workspace lock from this file. If an existing workspace lock
still uses GitHub SSH URLs, the pipeline replaces it with the canonical lock
only when package identities, every pinned state, and the lock metadata match.
Any other graph or lock difference stops for review. Tool preparation resolves
the pinned package versions before building. Xcode may fetch package sources
that are not cached; database generation uses only the reviewed repository
inputs. Developers can run `prepare-tools` to build the tools explicitly.

On GitHub Actions, the CI verifier passes `-skipMacroValidation` to the three
tool builds and to app and test builds, including test enumeration and
execution through Xcode. This skips fingerprint validation for every macro in
those commands. Local verification uses Xcode’s usual macro validation. The
reviewed package lock and package-plugin validation still apply.

`verify` runs source preflight, generation, and validation without installing
the candidate. It does not require or inspect an existing bundled database:

```sh
Scripts/pokedex-data-pipeline verify \
  --output-dir /absolute/path/outside-committed-resources
```

`verify` requires the tools to be built already. Neither command invokes
crawlers, opens Numbers, updates manifest hashes, or repairs missing inputs.
The pipeline, loader, and validator processes run with network access denied.

The standalone legacy `compare` command takes an explicit Core Data baseline. Scoped native qualification has a separate required comparison against the frozen semantic baseline.

```sh
Scripts/pokedex-data-pipeline compare \
  --candidate /path/to/Pokedex.sqlite \
  --baseline /path/to/reviewed-baseline.sqlite
```

Before copying `Pokedex.sqlite` into `PokedexCore`, the Xcode build phase
checks the legacy catalog metadata. Renaming `PokemonReference.sqlite` does
not make it an app resource. Ordinary builds consume an existing catalog.
CI passes the verified legacy candidate to the app stage without installing
it in the checkout. [Build-phase checks](../check-generated-pokedex-database.sh)

Exit codes are `0` for success, `2` for usage, prerequisite, manifest, path,
checksum, reviewed-input preflight, or acquisition-policy failures, `3` for
generation or installation failures, `4` for validation failures, and `5`
for semantic drift when an explicit baseline is supplied. Exit code `6` marks
a rejected cached database candidate. Exit code `7` marks an infrastructure
failure while checking a cache candidate or running a pipeline process. A
signal-terminated cache validation process is reported as infrastructure failure.
The scoped `verify-pokemon-reference` command rejects an unsafe output with
status `2`, reports a semantic or validation error with `5`, and propagates
a positive nonzero status from its compiled tool.

### Native Pokémon reference candidate

The app uses the complete Core Data `Pokedex.sqlite`. The separate
`PokemonReference.sqlite` covers Pokémon, forms, stats, Pokédex numbers,
abilities, moves, machines, learnsets and evolutions. The native writer builds
it from reviewed input files. Only the macOS verifier opens it, read-only.
The app, widget and complete-catalog cache continue to consume the legacy
format through their existing selection paths.

Learnset machine references retain the source machine on a National copy.
The entry's move and form belong to National. Breeding fathers are a set of
species and can be empty on a copied entry. Evolution rows and membership in
a form's family list are separate. Item-based methods retain the item's game
and name. [Issue #73](https://github.com/danielbyon/PikaDex/issues/73) owns
full item and location data, complete relationship validation and publication
of the two complete catalogs together.

Local and hosted catalog verification both call this command from the checkout.
`run_root` is the external build root supplied to that run. Its `work` directory
must contain the pinned macOS tools, the reviewed crawler checkout and the
accepted legacy candidate. The runner requires `NativePokemonVerification`
to be absent when it starts. For a separate diagnostic, give `--output-dir`
a new directory so the original output and any failure evidence survive.

```sh
W="${run_root:?Set run_root to the recorded release build root}/work"
PIKADEX_PIPELINE_BUILD_ROOT="$W" PIKADEX_CRAWLERS_ROOT="$W/PikaDexCrawlers" \
  Scripts/pokedex-data-pipeline verify-pokemon-reference \
    --legacy-database "$W/PipelineOutput/candidate/Pokedex.sqlite" \
    --baseline-manifest "$PWD/Scripts/DataPipeline/PokemonReferenceBaseline/projection-manifest.json" \
    --output-dir "$W/NativePokemonVerification"
```

The wrapper denies network access. The tool prepares normalized inputs from
the pinned sources, including after a freshly validated exact legacy cache hit.
It checks the legacy file and the separately generated native file against the
same frozen projection, reopens the native file read-only and exercises typed
queries. A native failure stops the catalog gate on either path. A passing
legacy check cannot authorize cache save or handoff to the app after that failure.

A successful invocation produces `PokemonReference.sqlite` and
`verification.json` under `work/NativePokemonVerification`. The canonical
runner binds their hashes and the frozen manifest to the legacy candidate.
When the command produces a safe report, the runner copies it to
`evidence/reports/pokemon-reference/verification.json` before evaluating the
exit status. A rejected output path can fail before a report exists. Keep the
gate log, exit status and any partial report. Generated databases stay out of
Git and the evidence upload.

The full capture of the original loader's records, relationships and findings
is retained outside the disposable verification workspace. Local and hosted
runs, including fork pull requests, read the compact baseline from the checkout.
The verifier checks both projection manifests and their artifact digests before
comparing either candidate. The first manifest covers the original five families.
The companion adds the move, machine, learnset and evolution rows and the two
form membership lists. Use the full capture to investigate a difference. Changing
an expectation requires a reviewed content decision.
[Five-family manifest](PokemonReferenceBaseline/projection-manifest.json) ·
[Four-family extension](MoveReferenceBaseline/projection-manifest.json)

To reproduce the companion metrics, use Python 3.11 or later to run
`MoveReferenceBaseline/derive.py` with
`--capture` pointing to the original full capture, `--previous` to
`PokemonReferenceBaseline`, and `--scratch` and `--output` to separate writable
directories. Compare the resulting metrics, projection definition and finding
multisets to the committed companion. The ordered query fixture has a separate
source. `MoveReferenceBaseline/CaptureReads.swift` reads a private copy of the
original Core Data database with the original PokedexCore framework. The
candidate's readback uses the SQLiteData reader.

The destination audit checks each captured relationship against a disk-backed
index of domain keys. It verifies required targets, optional slots and form
membership, including National entries with a source-game machine. Run it on
the retained capture to reproduce the separate audit receipt.

```sh
python3 -m Scripts.DataPipeline.MoveReferenceBaseline.audit_destinations \
  --capture "$capture" --scratch "$scratch" --receipt "$scratch/destinations.json"
```

Compare format and schema identity, semantic differences and exact file hashes
separately. Reconcile finding identities, severities and counts, including a
missing warning. Within the legacy catalog, check each form's three ability
slots against the named relationships and ability index inventory. Compare
stable ability names, slot roles and query results across formats. Reuse the
baseline only where the reviewed inputs and scope still match. [Persistence engineering guide](../../docs/agents/persistence.md)

## 3. Automated phases

1. `preflight` loads manifest schema version 4. It checks each input read by
   the loader for its repository-relative path, SHA-256, UTF-8 encoding,
   delimiter, required fields, row-identity policy, ordering contract,
   provenance, upstream evidence, and responsible manual step. Only the
   `uniqueKey` and `compositeUniqueKey` policies reject duplicate identities.
   Multiset inputs preserve repeated values, while positional tables require
   exact column positions and row widths. Loader-compatible blank or repeated
   headers produce warnings rather than schema errors.
2. `normalize` verifies the pinned checksums and creates derived copies under
   `<output>/normalized-inputs`. It canonicalizes line endings and JSON key
   ordering without changing reviewed files.
3. `DatabaseLoader` receives explicit repository-root, input-root, and output
   database arguments. It reads only normalized manifest inputs and creates
   `<output>/candidate/Pokedex.sqlite`. Candidate paths cannot resolve into
   committed resources.
4. `DatabaseValidator` opens the candidate with the authoritative compiled
   Core Data model and writes severity-sorted `validation.json` and
   `validation.txt` reports. Errors violate an established contract. Warnings
   describe accepted legacy anomalies, and informational findings document
   input traits.
5. The coordinator checks `DatabaseValidator`'s exit status before reading
   the reports. A nonzero status fails the pipeline even when report files
   exist. The validator checks SQLite integrity, Core Data model compatibility,
   dataset coverage, stable keys, and required relationships. Existing warnings
   remain in the reports.
6. `generate` installs the validated candidate at
   `Modules/PokedexCore/Resources/Database/Pokedex.sqlite`. It checkpoints and
   closes the candidate, stages it beside the resource directory, and
   exchanges the directories atomically. When an old database exists, the old
   database and its sidecars stay together in the `.Database.install-*`
   directory until the new installation is verified. An open database,
   unsafe resource directory, insufficient space, or incomplete candidate
   makes installation fail without replacing the existing store.

`compare` is a separate optional command. Given explicit candidate and
baseline paths, it builds canonical snapshot schema version 2 and compares
semantic attributes and relationships through domain keys rather than Core
Data object IDs. The comparison excludes generated ability-index lookup caches
because named relationships remain canonical. Shared baseline warnings pass;
new errors, severity increases, and semantic differences appear in the report.
The legacy `compare` command is optional. The scoped Pokémon baseline
comparisons are required in canonical local and hosted verification.

Preflight, validation, and semantic-comparison reports contain no runtime
timestamps, UUIDs, current directories, or machine-specific paths. The
installation summary is run-specific and records the retained backup
directory, so a maintainer can recover the previous database and sidecars.
Semantic comparison excludes SQLite page layout, WAL state, row IDs, Core Data
object IDs, and byte layout. It does not establish byte-for-byte SQLite
reproducibility.

## 4. Reviewed-input manifest

`pipeline-manifest.json` schema 4 defines the source boundary. Its sorted
`sourceInputs` array lists every file read by the current loader. The manifest
also pins the compiled Core Data model through `modelInputs`; it does not
require a checksum for a committed database. Each source entry records:

1. Repository-relative path and SHA-256.
2. UTF-8 encoding, format, delimiter, and required headers.
3. One explicit row-identity policy and its ordering or positional contract.
4. Provenance and repository evidence for the upstream source.
5. Numbers document and worksheet when the repository identifies them.
6. The responsible manual review or export step.
7. A transformation blocker when the exact manual rules are undocumented.

Manifest hashes record reviewed inputs. Acquisition and normalization do not
change them. A maintainer may update a reviewed-input hash after completing
the manual workbook and export review described in `NEW_GAME.md` and saving
the review artifacts.

Dataset identities in the generated database come from the compiled
`Game.allDatasets` and `Game.releasedGameMetadata` catalog. `Game.national`
is a required first-class dataset. The loader generates National records in
explicit aggregation passes.

## 5. Optional crawler staging

Crawler acquisition stays outside the reviewed-input boundary. It can run one
curated manifest entry at a time and requires both `--network` and an
individually reviewed entry with `verified: true`:

```sh
Scripts/pokedex-data-pipeline acquire \
  --crawler abilities \
  --network \
  --output-dir /absolute/path/acquisition-review
```

The crawler runs only in `<output>/acquisition/<crawler>/Crawlers`, with a
host allowlist. It emits deterministic `acquisition.json` and
`acquisition.txt` evidence that manual Numbers reconciliation remains
required. It does not copy staged output into `Crawlers/Data` or `Research`,
invoke the loader, update a checksum, or launch another crawler.

All curated entries currently remain `verified: false`. Shared requests use a
fixed user agent, a 30-second timeout, per-host rate limiting, bounded retries,
`Retry-After`, and an environment-supplied host allowlist. The requests accept
no credentials, cookies, API keys, or secrets. Raw pages and newly acquired
image sets require a separate redistribution review before they are committed.

## 6. Tool targets and legacy scheme

The static macOS `DatabasePipelineSupport` framework owns the native schema,
`@Table` mappings and typed queries. It links the `SQLiteData` package product.
`DatabaseLoader`, `DatabaseValidator`, `DatabasePipeline` and the
`DatabasePipelineTests` XCTest bundle also link `SQLiteData` directly. The
support-only configuration left `IssueReporting` symbols unresolved at final
link. Each product can now resolve those references while the shared source
stays in one target. The iOS app and extensions have no
SQLiteData product link. [Xcode target configuration](../../Pokedex.xcodeproj/project.pbxproj)

`DatabaseLoader/Config.txt` remains temporarily as legacy developer
configuration. The shared `DatabaseLoader` scheme supplies explicit safe
paths and writes to `build/data-pipeline-legacy`. The canonical `generate`
command ignores the legacy file and always uses normalized manifest inputs.

## 7. Baseline characterization and follow-ups

1. The historical legacy run recorded 246 duplicate snapshot-key warnings: one for
   `StoredLocationMap` and 245 for `StoredLocationPokemon`. These warnings
   reflect repeated rows preserved by multiset inputs. The snapshot keys do
   not establish uniqueness, so the findings remain visible in validation
   reports.
2. Fourteen former `StoredPokemonForm.z_primaryAbility` findings were
   validator false positives. The compiled model and runtime API define this
   relationship as optional, so the required-relationship check no longer
   reports them.
3. Regeneration changes ability numeric indices and matching form lookup
   caches while preserving named ability relationships. Snapshot schema
   version 2 treats those generated caches as nonsemantic.
4. A previous comparison reported 78 `StoredPokemon.z_spriteName` differences
   for Pokémon 1000 through 1025. A later comparison against a preserved
   independent database copy produced matching semantic digests and no
   differences. The earlier comparison's baseline identity is unavailable, so
   that 78-row finding remains unconfirmed until it is repeated against the
   exact baseline.
5. The crawler-to-Numbers transformations and the legacy JSON review chain
   remain undocumented manual-workflow follow-ups. Missing evidence has not
   been synthesized or fetched. The pinned inputs remain the compatibility
   baseline until their provenance is documented.

## 8. Installation recovery

After a successful installation, `reports/summary.txt` records the sibling
directory that contains the previous `Pokedex.sqlite` and its sidecars. Keep
that directory until the new build is accepted. If installation reports an
error or the process stops, stop PikaDex and any build process that may have
the database open. Use `lsof` to check the database and sidecars. Inspect the
resource directory and each `.Database.install-*` directory before restoring
anything. If the process stops before the directory exchange, the previous
database remains at the resource path and the staging directory contains the
candidate. After an exchange that replaces an existing resource, the staging
directory contains the previous database and sidecars. A hard stop may happen
before the summary is written; in that case, locate the staging directory under
`Modules/PokedexCore/Resources` and inspect its contents.

Run these commands only after confirming that `ROLLBACK` contains the
previous resource directory and `Database` contains the replacement. If
`Database` still contains the previous database and the staging directory
contains the candidate, leave the resource in place and do not run these moves.
Otherwise, use the exact previous-directory path as `ROLLBACK`, choose a new
unused path for `FAILED`, and run the commands from the repository root:

```sh
RESOURCE_PARENT=Modules/PokedexCore/Resources
ROLLBACK='/exact/path/from/reports/summary.txt'
FAILED="${RESOURCE_PARENT}/.Database.failed-unique"
mv "${RESOURCE_PARENT}/Database" "${FAILED}"
mv "${ROLLBACK}" "${RESOURCE_PARENT}/Database"
```

If the second move fails, the new database remains at `FAILED` and the old
directory stays at `ROLLBACK`. Fix the problem and retry the second move. If
there is no `Database` directory because the process stopped between moves,
move the verified rollback directory directly into place. Keep the failed and
rollback directories until the restored database is confirmed.

## 9. Release verification

Run uncached local verification from a PikaDex checkout. The runner provisions
the crawler revision in `crawler-source.json` and the packages in the checked-in
lock. Use a fresh external build root for every run. The runner clears its own
`work` and `evidence` directories when it starts in an existing root.

```sh
scratch=$(cd "${TMPDIR:-/tmp}" && pwd -P) &&
  run_root=$(mktemp -d "$scratch/pokedex-release-verification.XXXXXXXX") &&
  PIKADEX_RELEASE_BUILD_ROOT="$run_root" Scripts/pokedex-release-verification
```

The runner calls `verify` with
`$PIKADEX_RELEASE_BUILD_ROOT/work/PipelineOutput` as its output directory.
Catalog generation and validation run offline. Builds select the candidate at
`$PIKADEX_RELEASE_BUILD_ROOT/work/PipelineOutput/candidate/Pokedex.sqlite`.
The runner leaves the checkout's generated database and SQLite sidecars
unchanged. DerivedData is stored under
`$PIKADEX_RELEASE_BUILD_ROOT/work/DerivedData`.

Hosted CI first runs `python3 -m Scripts.run_python_regression_tests`. It then
calls `python3 Scripts/ci_catalog_verification.py` with `prepare`, `catalog`,
`app` and `finalize` in separate workflow steps. The `catalog` step owns both
legacy selection and the scoped native check. [Simulator CI workflow](../../.github/workflows/ci.yml)

The `DatabasePipelineTests` gate records Xcode's compiled test inventory, then
uses `xcodebuild build-for-testing` with the `platform=macOS,arch=arm64`
destination. The bundle runs through
`Scripts/run-xctest-bundle-with-network-denied`, which invokes
`/usr/bin/xcrun xctest` with network access denied. The test bundle is at
`$PIKADEX_RELEASE_BUILD_ROOT/work/DerivedData/Build/Products/Debug/DatabasePipelineTests.xctest`.

The `Modules` tests open the catalog through the `PokedexCore` bundle. Pipeline
tests use temporary SQLite fixtures and fake process runners; they do not
invoke live crawlers or require Numbers. See `NEW_GAME.md` for the released-game
workflow.

## 10. CI catalog cache

The workflow key is `pikadex-catalog-v1-<sha256>`. Fingerprinting runs before
crawler checkout, workspace-lock creation, and package resolution. It hashes
the tracked Swift files in `DatabaseLoader/`, `DatabaseValidator/`,
`Scripts/DatabasePipeline/`, `Scripts/DatabasePipelineSupport/`, and
`Modules/PokedexCore/`, excluding tests and DocC documentation. It also hashes
the complete `Pokedex.xcdatamodeld` bundle, including `.xccurrentversion`, the
project configuration, the database tool schemes, generation and verification
scripts, pipeline manifest, crawler pin and canonical package lock. The key
includes the native schema and mappings in the support target, the Python
projection and verification code, and the files in `PokemonReferenceBaseline/`.
The fingerprint records the reviewed-source and model identities and the
pinned crawler revision. The cache payload still contains only the complete
legacy database and its metadata. [Fingerprint inputs](../catalog_cache.py)

The scalar inputs are the Python, Xcode, and Swift versions; macOS version and
build; macOS SDK version and build; architecture; and
`PIKADEX_PIPELINE_CONFIGURATION` (default `Debug`). CI observes these values
before provisioning and again when validating the catalog-to-app handoff. It
retains the first observation in `toolchain.json` and the second in
`toolchain-stage-two.json`. The fingerprint does not read complete resolved
Xcode build-setting maps.

The fixed preparation values are the `DatabaseLoader` package-resolution scheme,
the `DatabaseLoader`, `DatabaseValidator`, and `DatabasePipeline` build schemes,
the `generic/platform=macOS` destination, package flags
`-onlyUsePackageVersionsFromResolvedFile` and `-skipPackageUpdates`, offline
flags `-disableAutomaticPackageResolution`,
`-onlyUsePackageVersionsFromResolvedFile`, and `-skipPackageUpdates`, and
command overrides `PIKADEX_SKIP_GENERATED_DATABASE_CHECK=YES` and
`CODE_SIGNING_ALLOWED=NO`. The only environment overrides are `ARCHS`,
`SDKROOT`, `SWIFT_VERSION`, `ONLY_ACTIVE_ARCH`,
`MACOSX_DEPLOYMENT_TARGET`, and `IPHONEOS_DEPLOYMENT_TARGET`. The fingerprint
does not use the checkout commit, simulator identity, or complete resolved
build-setting output. It excludes unrelated artwork, app-only resources, the
UserData model, tests, and documentation.

The cache behavior below applies to the complete legacy artifact. The scoped native candidate has its own verification step.

GitHub Actions restores only the exact key; there are no fallback restore keys.
The stable payload path is `build/ci-catalog-cache/payload`. A restored database
is copied into the run's candidate directory only after current preflight,
model, integrity, and offline validation pass. The validation report and
companion evidence must agree on candidate digest, byte count, semantic digest,
and validation-report digest and size. Cached manifest and crawler revisions
must match the current fingerprint inputs. The original source commit and
producing workflow run and attempt remain provenance fields; they do not need
to match the current checkout or run. Metadata records provenance and does not
prove semantic validity.

Before app verification, every catalog prerequisite gate must have a complete
passing record. Stage two observes the toolchain again and checks the
candidate's digest, byte count, regular-file device and inode, closed state,
and absence of SQLite sidecars. Both stages record and verify the workflow
definition SHA and ref as part of the run identity. Malformed or rejected
cached data falls back to source verification when reviewed inputs and cache
infrastructure are healthy. Input drift or infrastructure failures stop the
run and retain their evidence.
The payload contains a standalone SQLite database and its source commit,
pipeline manifest digest, crawler revision, semantic digest, and producing
workflow run and attempt. Sidecars are rejected. Cache metadata is capped at
64 KiB before JSON parsing. The cache save step runs before app builds and
simulator suites. A successful save step alone does not establish that GitHub
published the entry.
