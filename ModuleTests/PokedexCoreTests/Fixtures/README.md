# Historical user-data fixtures

The 2.1.2 format comes from PikaDex revision `7ab48be8c67d3e6c0d3d6a8c8bb08220feb07593`. The fixture records are synthetic.

1. `HistoricalUserData.xcdatamodel` comes from `Modules/PokedexCore/Persistence/UserData.xcdatamodeld/UserData.xcdatamodel/contents`, Git blob `d15e2e9dfdbcf8c56b17cb3bece2fbeb02e67522`. The fixture omits `codeGenerationType="class"` so Xcode does not generate another `StoredCaughtPokemon` class. With Xcode 27.2, `momc --action compile` emits identical model bytes for both definitions. `PersistenceBootstrapTests` writes temporary rows using the historical model and raw attribute names. The game indexes come from the tagged `Game` order. Pikachu's index comes from the tagged `Research/Pokemon.tsv`.
2. The team JSON in `TeamTests` follows the tagged `Team`, `TeamMember`, `Game`, and `TeamStorage` sources. The old writer stored JSON data under `teams-<game>`, used raw game strings, and omitted absent optional fields.
3. The settings and purchase tests use the tagged `AppSettings`, `AppGroupStorage`, `PurchasedProductState`, and purchase mask definitions. The historical All Switch Games mask sets bits 28 through 36 and is stored as JSON data.

The tests create their own defaults suites and temporary SQLite store. The purchase test supplies an in-memory cloud store.
