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
5. The canonical `generate` command installs a validated Core Data/native
   SQLite pair at the local resource path. Generated files stay local; the
   reviewed inputs, compiled model and versioned native schema define the
   reproducible outputs.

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

CI computes a format-aware fingerprint before provisioning the crawler
checkout or Swift packages. The catalog stage then checks out the pinned
crawler revision and prepares pinned tools. A pair cache entry contains both
catalogs and their validation evidence. The runner checks the exact payload,
current input identity and cached legacy candidate before handoff. A miss or
rejected candidate follows the source-verification path. The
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
generates and validates both catalogs, compares their semantics and findings
with the frozen baseline, and installs the complete pair under
`Modules/PokedexCore/Resources/Database/`:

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
tool builds, the app build and the Xcode test commands. This skips fingerprint validation for every macro in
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

Before packaging, the Xcode build phase validates the exact pair descriptor,
both artifact identities and the native schema metadata. It copies
`Pokedex.sqlite`, `PokemonReference.sqlite` and `CatalogPair.json` together.
Ordinary builds consume existing generated resources. CI stages the validated
pair for the app build without installing it in the checkout.
[Build-phase checks](../check-generated-pokedex-database.sh)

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

`Pokedex.sqlite` remains the complete Core Data catalog used by current app
and widget features. `PokemonReference.sqlite` contains all fifteen semantic
families. The six added families are locations, location maps, Pokémon found
at locations, items, bag item information and berry item information. The
native writer reads the reviewed inputs directly. The verifier and the app
open the native file read-only.

The unchanged legacy loader remains the independent source for the frozen
semantic baseline. Each generated legacy and native catalog is compared with
that baseline for records, relationships, ordering and validator findings.
The original loader is not refreshed to match the new writers. The pair
descriptor binds both closed files to one input identity and generation and
records each file's format, size and SHA-256 digest.

`PersistenceBootstrap` validates the exact pair and opens the native file
read-only before opening writable user data. The app supplies that reader
through `PersistenceStores.nativeCatalog` and the `nativeCatalogDatabase`
dependency. A failed live bootstrap stops app startup or dependency
resolution. Tests use isolated schema-valid readers, and previews use their
own bootstrapped stores. Issue #73 leaves app and widget queries on Core Data;
#59 owns the first production consumer migration. The writable user-data store
remains the authority for personal data.

Learnset machine references retain the source machine on a National copy.
The entry's move and form belong to National. Breeding fathers are a set of
species and can be empty on a copied entry. Evolution rows and membership in
a form's family list are separate. Item-based methods retain the item's game
and name. Location queries preserve dataset identity, ordered results and
their relationship destinations.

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
the pinned sources. It checks the legacy file and the generated native file
against the frozen projections, validates findings in both formats, reopens
the native file read-only and exercises typed queries. A native failure stops
the catalog gate. A passing legacy check cannot authorize cache save or handoff
to the app after that failure.

A successful invocation produces `PokemonReference.sqlite`,
`CatalogPair.json`, `pair-validation.json` and `verification.json` under
`work/NativePokemonVerification`. The canonical runner binds their hashes and
the frozen manifests to the legacy candidate.
When the command produces a safe report, the runner copies it to
`evidence/reports/pokemon-reference/verification.json` before evaluating the
exit status. A rejected output path can fail before a report exists. Keep the
gate log, exit status and any partial report. Generated databases stay out of
Git and the evidence upload.

The full capture of the original loader's records, relationships and findings
is retained outside the disposable verification workspace. Local and hosted
runs, including fork pull requests, read compact manifests from the checkout.
The verifier checks each manifest and artifact digest before comparing a
candidate. The frozen baseline has three linked projections: five semantic
families in [the Issue #71 manifest](PokemonReferenceBaseline/projection-manifest.json),
four in [the Issue #72 extension](MoveReferenceBaseline/projection-manifest.json),
and six in [the Issue #73 coexistence companion](CatalogCoexistenceBaseline/projection-manifest.json).
Together they cover all fifteen families. The Issue #73 derivation authenticates
the retained capture and both earlier manifests; it does not refresh either
earlier baseline. Use the retained capture to investigate differences. A
changed expectation needs a reviewed content decision.

To reproduce the six-family companion, use Python 3.11 or later:

```sh
python3 Scripts/DataPipeline/CatalogCoexistenceBaseline/derive.py \
  --capture "$capture" --scratch "$scratch" --output "$output"
```

The capture must be the retained Issue #71 snapshot. The script verifies its
manifest and semantic digest, checks the Issue #71 and #72 projection hashes,
then writes the derived definition and finding multisets. Give `--scratch` and
`--output` separate writable directories. The verifier pins the derivation
script and all three manifests, so edits to the frozen evidence fail before
catalog comparison. The #72 ordered query fixture remains separate:
`MoveReferenceBaseline/CaptureReads.swift` reads a private copy of the original
Core Data database with the original PokedexCore framework, while candidate
queries use SQLiteData.

The destination audit checks each captured relationship against a disk-backed
index of domain keys. It verifies required targets, optional slots and form
membership, including National entries with a source-game machine. Run it on
the retained capture to reproduce the separate audit receipt.

```sh
python3 Scripts/DataPipeline/MoveReferenceBaseline/audit_destinations.py \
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
6. `generate` validates the native catalog and promotes the complete resource
   pair. It stages both catalogs and `CatalogPair.json` beside
   `Modules/PokedexCore/Resources/Database`, then exchanges the directories as
   one operation. The previous resource directory stays together in a
   `.Database.install-*` recovery directory until the promoted pair is checked.
   An open file, unsafe resource directory, insufficient space or incomplete
   pair leaves the previous resources in place.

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

`PokedexCore` owns the native schema, migrations, typed table mappings, queries
and read-only pair reader. The Xcode project links the pinned `SQLiteData`
product to the module and the existing macOS pipeline targets that generate
and validate the catalog. App features receive the reader through
`PokedexCore`; they do not construct another catalog connection.
[Xcode target configuration](../../Pokedex.xcodeproj/project.pbxproj)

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

After a successful pair installation, `reports/summary.txt` records the sibling
directory that contains the previous resource pair. Keep it until the new
build is accepted. If installation reports an error or the process stops,
stop PikaDex and any build process that may have either catalog open. Inspect
`Database` and every `.Database.install-*` directory before restoring
anything. The legacy database, native database and descriptor move together.
A process stopped before directory exchange leaves the prior resources at
`Database`; a process stopped after exchange leaves the prior directory in the
recovery location. A hard stop can occur before the summary is written, so
inspect the directory contents and pair descriptor directly.

Run these commands only after confirming that `ROLLBACK` names the previous
resource directory and `Database` contains the replacement pair. If `Database`
still contains the previous pair, leave it in place. Otherwise, use the exact
previous-directory path as `ROLLBACK`, choose a new unused path for `FAILED`,
and run the commands from the repository root:

```sh
RESOURCE_PARENT=Modules/PokedexCore/Resources
ROLLBACK='/exact/path/from/reports/summary.txt'
FAILED="${RESOURCE_PARENT}/.Database.failed-unique"
mv "${RESOURCE_PARENT}/Database" "${FAILED}"
mv "${ROLLBACK}" "${RESOURCE_PARENT}/Database"
```

If the second move fails, the new pair remains at `FAILED` and the old
directory stays at `ROLLBACK`. Fix the problem and retry the second move. If
there is no `Database` directory because the process stopped between moves,
move the verified rollback directory directly into place. Keep both directories
until the restored pair opens and the build is confirmed.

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
`$PIKADEX_RELEASE_BUILD_ROOT/work/PipelineOutput` as its output directory, then
runs the scoped native verifier against the frozen baseline. Catalog generation
and validation run offline. The app build selects the verified catalog pair
from the run's candidate output. The runner leaves the checkout's generated
resources and SQLite sidecars unchanged. DerivedData is stored under
`$PIKADEX_RELEASE_BUILD_ROOT/work/DerivedData`.

Hosted CI first runs `python3 -m Scripts.run_python_regression_tests`. It then
calls `python3 Scripts/ci_catalog_verification.py` with `prepare`, `catalog`,
`app` and `finalize` in separate workflow steps. The `catalog` step owns both
legacy selection and the scoped native check. [Simulator CI workflow](../../.github/workflows/ci.yml)

Simulator suites invoke the checked-in test plans and retain each native result
bundle. CI requires a successful xcodebuild command and a readable native
summary with at least one executed test, zero failures and zero skips. It trusts
Xcode to select and execute the tests specified by the plan and does not
reconstruct target, bundle or test participation. XCUITest execution remains
disabled. The registry selects suite, scheme, platform and plan; the checked-in
`.xctestplan` owns iOS target selection and participation. Each configured iOS
suite requires a fresh nonempty result bundle and Passed native summary. The
finalizer checks artifact presence; app-stage validation checks readability and
summary validity. No separate destination requalification is added. The
`DatabasePipelineTests` target uses the
`xcodebuild build-for-testing` command with the `platform=macOS,arch=arm64`
destination. The bundle runs through
`Scripts/run-xctest-bundle-with-network-denied`, which invokes
`/usr/bin/xcrun xctest` with network access denied. The test bundle is at
`$PIKADEX_RELEASE_BUILD_ROOT/work/DerivedData/Build/Products/Debug/DatabasePipelineTests.xctest`.

The runner reads the required suite names, schemes, platforms and native plans
from [the canonical registry](../release-verification-suites.json). Module
tests open the catalog through the `PokedexCore` bundle. Pipeline tests use
temporary SQLite fixtures and fake process runners. They do not invoke live
crawlers or require Numbers. See `NEW_GAME.md` for the released-game workflow.

## 10. CI catalog cache

CI uses `pikadex-catalog-pair-v1-<sha256>` for the complete pair. The legacy
`pikadex-catalog-v1-<sha256>` format remains separate. Fingerprinting runs before
crawler checkout, workspace-lock creation, and package resolution. It hashes
the tracked Swift files in `DatabaseLoader/`, `DatabaseValidator/`,
`Scripts/DatabasePipeline/`, `Scripts/DatabasePipelineSupport/`, and
`Modules/PokedexCore/`, excluding tests and DocC documentation. It also hashes
the complete `Pokedex.xcdatamodeld` bundle, including `.xccurrentversion`, the
project configuration, the database tool schemes, generation and verification
scripts, pipeline manifest, crawler pin and canonical package lock. The key
covers the native schema and mappings in `PokedexCore`, the Python projection
and verification code, and the original, move and coexistence baseline
definitions. The fingerprint records reviewed-source and model identities and
the pinned crawler revision. The pair payload contains both databases, their
descriptor and validation evidence. [Fingerprint inputs](../catalog_cache.py)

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

The pair cache restores both formats and their bound validation evidence under one exact key.

GitHub Actions restores only the exact key; it has no fallback restore keys.
The stable payload path is `build/ci-catalog-cache/payload`. It contains both
catalog files, `CatalogPair.json`, `verification.json`,
`pair-validation.json` and `metadata.json`. The descriptor binds each file's
name, format, size and digest to a shared generation and input identity. The
cache inspector rejects missing or extra files, sidecars, unsafe file types,
digest mismatches and reports that do not bind to the pair. The current
cached-candidate validator rechecks the legacy database against reviewed
inputs before the pair is staged for app packaging. Before handoff, the offline
verifier copies the accepted native database into isolated scratch, reruns its
schema and integrity checks, compares all fifteen semantic families and finding
multisets with the frozen baselines, and repeats the typed readbacks. It does
not regenerate the native file on a cache hit. A failed fresh comparison blocks
the cache save and app handoff.

The pair report and validation record retain the comparison results and bind
them to the exact descriptor and catalog digests. The source commit and
producing workflow run remain provenance fields; they can differ from the
current checkout and run when the exact fingerprint is unchanged. Metadata
records provenance and does not establish semantic validity by itself.

Before app verification, every catalog prerequisite gate must have a
complete passing record. Stage two observes the toolchain again and checks
both artifacts' digests, sizes, regular-file identities, closed states and
SQLite sidecars. Both stages bind evidence to the workflow run, attempt,
definition SHA and ref. A rejected cache candidate falls back to source
verification when inputs and cache infrastructure are healthy. Input drift or
infrastructure failures stop the run and retain their evidence.

The `force_database_regeneration` input skips cache restore and save and runs
the offline source path. The build phase validates the selected pair descriptor
and native schema before copying the three application resources. Cache
metadata has a size limit before JSON parsing. Cache-save success does not
prove GitHub published the entry.

Local and hosted qualification use every required suite from the [canonical registry](../release-verification-suites.json).
Q09 uses controlled L2 tests of the production selector and provisioning path;
the mixed-pair negative case needs no additional full-catalog generation or
hosted campaign. Q12 preserves supported-platform compatibility and the
existing canonical gates. Separate macOS or Catalyst installed-app campaigns
require evidence of need and approval for the cost increase.

## Issue #73 threat and qualification map

The frozen baseline and [approved assurance contract](https://github.com/danielbyon/PikaDex/issues/73#issuecomment-7646207483)
govern these controls. Test names below refer to the repository's existing
Python modules and XCTest targets.

| Threat | Control and evidence |
| --- | --- |
| T01 semantic regression | Compare all fifteen families, ordered records and relationships against the frozen coexistence projection in `Scripts/pokemon_reference_verification.py`; retain changed-row diagnostics on failure. |
| T02 shared regression against the independent baseline | Keep the original loader capture and projection manifests immutable; compare legacy and native outputs independently in `Scripts.tests.test_pokemon_reference_verification`. |
| T03 invalid native schema | Apply versioned SQLiteData migrations and validate migration history, schema, integrity, foreign keys and metadata in `NativeCatalogReader` and `NativeReaderQualificationTests`. |
| T04 validator finding regression | Reconcile finding identities, severities and occurrence counts in both directions; exercise warning disappearance and changed-count cases in `Scripts.tests.test_pokemon_reference_verification`. |
| T05 incorrect typed reads | Run production typed queries over the generated native database and compare materialized results with the frozen ordered-read fixtures. |
| T06 invalid artifact admission | Require the exact pair inventory, descriptor, artifact hashes, sizes, closed files and no SQLite sidecars in the cache inspector and build-phase check. |
| T07 cache identity error | Use format-specific fingerprints that include the schemas, generation and verification sources, pinned inputs and coexistence baseline; reject non-exact keys and stale payload evidence. |
| T08 mixed-generation pair | Bind both file identities to one generation and input identity; reject any mismatch during selection, restore and packaging. |
| T09 interrupted promotion | Stage and exchange the full resource directory; inject interruption at first-party promotion boundaries and verify old-or-new recovery in `PipelineCoordinatorTests`. |
| T10 packaging error | Copy the exact three application resources only after descriptor and schema checks; open the bundled pair through `PersistenceBootstrapTests`. |
| T11 authority violation | Inject the native catalog as a read-only `DatabaseReader`; retain the writable user-data authority and verify dependency identity in composition tests. |
| T12 qualification regression | Run the canonical local and hosted gates using the registry's suite selection and checked-in iOS test plans' target selection, with no skips and retained candidate-bound evidence. |
| T13 excessive coexistence cost | Measure generation, validation, packaging and CI elapsed time separately; keep Q09 and Q12 within their approved L2 and canonical-gate boundaries. |

| Obligation | Required qualification |
| --- | --- |
| Q01 | Generate and compare the six remaining semantic families as part of the complete fifteen-family catalog. |
| Q02 | Compare both formats with the unchanged independent baseline, including ordering and relationship destinations. |
| Q03 | Validate complete schema, integrity, migration history, metadata and artifact identities. |
| Q04 | Compare validator findings by identity, severity and meaningful multiplicity; detect disappearances. |
| Q05 | Exercise typed native queries against generated catalog data and compare ordered results. |
| Q06 | Generate directly from pinned reviewed inputs with network access denied. |
| Q07 | Exercise exact format-aware cache keys, payload acceptance, rejection, regeneration and handoff. |
| Q08 | Validate common generation/input identity and both artifact digests before selection and promotion. |
| Q09 | Use L2 controlled tests of the actual selector and provisioning code; do not add a full-catalog generation or hosted campaign for the mixed-pair negative case. |
| Q10 | Inject promotion interruption through existing first-party hooks and verify complete-pair recovery. |
| Q11 | Qualify cache miss, exact hit and forced-regeneration paths, retaining separate evidence. |
| Q12 | Preserve current supported-platform compatibility, read-only native provisioning and Core Data app/widget consumers under existing canonical gates. Separate installed-app campaigns for macOS or Catalyst are outside scope. |
| Q13 | Give tests and previews independent schema-valid native stores and verify no access to production user data. |
| Q14 | Keep the canonical required-suite registry authoritative. Under the Owner-approved [#85 amendment](https://github.com/danielbyon/PikaDex/issues/85#issuecomment-8115052837), checked-in Xcode plans own native test selection and participation. |
| Q15 | Update persistence guidance, ADRs and the consumer inventory; keep #59 as the first feature migration and #61 as the separate writable-store cutover. |
| Q16 | Record measured generation, validation, cache, packaging and CI costs beside workload, input identity, toolchain, machine, file sizes and candidate revision. Label estimates separately. |
| Q17 | Obtain an independent non-authoring review of the complete candidate diff and review any correction delta. |
| Q18 | Final archive and distribution qualification remains release-required and deferred. |
| Q19 | Exhaustive engine, operating-system and physical exhaustion qualification is excluded. |
