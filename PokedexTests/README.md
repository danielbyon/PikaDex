# Test target ownership

The shared `PokedexTests` scheme runs two app-hosted targets.
`PokedexTests` covers URL parsing, the app's custom scheme registration,
and isolated launch authorization. `PokedexWidgetExtensionTests` covers widget
rendering, Team and intent selection, and the links used by widget content.

`PokedexConcurrencyTests` owns mounted app state and persistence coverage,
including `DependencyAndTeamStoreTests.swift`. That file checks app dependency
identity, hosted screens, and Team URL behavior with isolated defaults and
stores. Its Team URL case invokes the production callback on a mounted root and
checks the selected game and live navigation state without requesting OS URL
delivery.

The [#85 decision](https://github.com/danielbyon/PikaDex/issues/85#issuecomment-8082841102)
retires XCUITest execution. Keep the Swift source for reference only. The
[suite registry](../Scripts/release-verification-suites.json) selects unit
bundles. Use the [testing boundary](../docs/agents/feature-architecture.md)
when reviewing the following open application wiring claims under #54, #58
and #70. Existing domain and rendering checks cover parts of these flows.
None establishes the whole journey.

| Former journey | Remaining claim to check in application code |
| --- | --- |
| Storage full | Block startup until acknowledgment and request termination. |
| Home and game selection | Apply game-specific section availability after selection. |
| Pokémon search | Route a selected result to its detail and related ability. |
| Reference sections | Open the selected move, ability, item, location and nature. Follow type links to moves and machines. |
| Teams | Save a team and member edits, then reopen the saved member. |
| Dual Type selection | Bind both selections to the displayed effectiveness. |
| Dual Type navigation | Open the West Sea form and preserve the return path. |
| Battle Assistant | Update move guidance for the selected Pokémon and level. |
| Settings and Store | Keep the height preference across relaunch. Show the unavailable store state, hide restore and handle dismissal. |

Use focused integration, reducer, rendering or accessibility checks where a
claim remains unique. #59 stays paused. The built package check covers
extension linkage and duplicate catalogs. It makes no claim about installation.

Reusable domain contracts belong to `PokedexCoreTests` and run through the shared `Modules` scheme:

1. `StatCalculatorTests.swift` protects stat calculation, nature factors, and pre-Generation-II HP-IV branches.
2. `TeamTests.swift` protects deterministic Team and PokéPaste formatting.
3. `GameBitwiseValueTests.swift` protects every persisted released-game value and the National sentinel.

Reusable UI contracts belong to `PokedexUIComponentTests` in `ModuleTests/PokedexUIComponentTests`. Its tests cover navigation environment access and clearing, form-selection callbacks, string bindings for both search query modes, and the once-only appearance modifier. This target also runs through the shared `Modules` scheme.

## Legacy test disposition

Every removed legacy test was inspected before deletion. The exact disposition is:

| Removed file | Disposition |
| --- | --- |
| `PokedexTests.swift` | Deleted because it was the untouched generated XCTest template and asserted no product behavior. |
| `StatCalculatorTests.swift` | Moved to `ModuleTests/PokedexCoreTests/StatCalculatorTests.swift`; the same six examples remain and focused branch cases were added. |
| `TeamTests.swift` | Moved to `ModuleTests/PokedexCoreTests/TeamTests.swift`; the complete snapshot remains and focused PokéPaste cases were added. |
| `Database/DatabaseTests.swift` | Deleted because its app-bundle model setup and `PokemonForm` API no longer match production. Store creation and saving are protected by `PersistenceBootstrapTests.testInMemoryStoresAreReadyAndPreserveContextConfiguration` and `QueryLayerTests.testFetchedResultsUpdatesAfterInsertAndDelete`. |
| `Database/ModelObjectBaseTestCase.swift` | Deleted because it was only the obsolete app-bundle Core Data harness and helper superclass; it contained no tests. `PersistenceBootstrapTests` owns the current injectable store harness. |
| `Database/Model Objects/AbilityTests.swift` | Deleted because it exercised obsolete generated accessors on the removed `Ability` managed-object API. Current ability dataset behavior is protected by `PokedexCoreTests.testNationalAbilitiesUseAuthoritativeNationalDescriptions` and `testNationalAbilityFilterDoesNotApplyReleasedGenerationCutoff`. |
| `Database/Model Objects/BreedLearnsetEntryTests.swift` | Deleted because its only test body was empty and commented out. |
| `Database/Model Objects/EvolutionTests.swift` | Deleted because it only round-tripped a generated Core Data `name` accessor. |
| `Database/Model Objects/FormInfoTests.swift` | Deleted because the `PokemonForm` API no longer exists. Current form-query behavior is protected by `PokedexCoreTests.testNationalDetailUsesDirectDatasetFilter` and `QueryLayerTests.testDetailAndRelationshipHeavyRequestsPreserveSpecialSettings`. |
| `Database/Model Objects/LevelLearnestEntryTests.swift` | Deleted because its only test body was empty and commented out. |
| `Database/Model Objects/MachineLearnsetEntryTests.swift` | Deleted because its only test body was empty and commented out. |
| `Database/Model Objects/MoveInfoTests.swift` | Deleted because the `MoveInfo` production API no longer exists. Current move dataset identity is protected by `PokedexCoreTests.testNationalGameKeyedQueriesReturnOnlyNationalRows` and `CanonicalSnapshotTests.testStableKeySchemaCoversEveryCatalogEntity`. |
| `Database/Model Objects/MoveTests.swift` | Deleted because it depended on the removed `MoveInfo` API and otherwise only round-tripped generated accessors. Current move query and identity behavior is protected by `PokedexCoreTests.testNationalGameKeyedQueriesReturnOnlyNationalRows` and `CanonicalSnapshotTests.testStableKeySchemaCoversEveryCatalogEntity`. |
| `Database/Model Objects/PokedexEntriesTests.swift` | Deleted because the entire file, including both test bodies, was commented out. |
| `Database/Model Objects/PokedexNumbersTests.swift` | Deleted because it only round-tripped generated Core Data accessors. |
| `Database/Model Objects/PokemonTests.swift` | Deleted because it depended on the removed `PokemonForm` API and otherwise only round-tripped generated accessors. Current Pokémon dataset and form relationships are protected by `PokedexCoreTests.testNationalPokemonDatasetIsCompleteAndContiguous` and `testNationalDetailUsesDirectDatasetFilter`. |
| `Database/Model Objects/StatsTests.swift` | Deleted because it only round-tripped generated Core Data accessors. Stat domain behavior is protected separately by `ModuleTests/PokedexCoreTests/StatCalculatorTests.swift`. |
| `Database/Model Objects/TutorLearnsetEntryTests.swift` | Deleted because its only test body was empty and commented out. |

Pipeline implementation tests remain in `PokedexTests/DatabasePipeline` on disk but belong only to the `DatabasePipelineTests` target. Concurrency tests remain in `PokedexTests/Concurrency` on disk but belong only to `PokedexConcurrencyTests`. Neither membership changed during this test modernization.

## Running the hosted tests

Run the app-owned tests using the simulator application host:

```sh
rtk xcodebuild test \
  -project Pokedex.xcodeproj \
  -scheme PokedexTests \
  -destination 'platform=iOS Simulator,name=iPhone 17 Pro'
```
