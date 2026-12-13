//
//  PersistenceBootstrapTests.swift
//  PokedexCoreTests
//
//  Copyright © 2026 Daniel Byon. All rights reserved.
//

import CoreData
import SQLiteData
import XCTest

@testable import PokedexCore

/// Records concurrent cache calls while protecting its mutable results with a lock.
/// The cache serializes loading internally, and this probe never exposes its stores.
private final class ConcurrentCacheProbe: @unchecked Sendable {

    private let cache: PersistenceBootstrap.Cache
    private let lock = NSLock()
    private var storeIdentifiers: [ObjectIdentifier] = []
    private var failures = 0

    init(cache: PersistenceBootstrap.Cache) {
        self.cache = cache
    }

    func loadAndRecord() {
        do {
            let identifier = ObjectIdentifier(try cache.load())
            lock.lock()
            storeIdentifiers.append(identifier)
            lock.unlock()
        } catch {
            lock.lock()
            failures += 1
            lock.unlock()
        }
    }

    var failureCount: Int {
        lock.lock()
        defer { lock.unlock() }
        return failures
    }

    var distinctStoreCount: Int {
        lock.lock()
        defer { lock.unlock() }
        return Set(storeIdentifiers).count
    }
}

/// Runs result assertions only after the dispatch group reports successful completion.
private func runAssertionsAfterSuccessfulWait(
    _ waitResult: DispatchTimeoutResult,
    onTimeout: () -> Void,
    assertions: () -> Void
) -> Bool {
    guard waitResult == .success else {
        onTimeout()
        return false
    }

    assertions()
    return true
}

final class PersistenceBootstrapTests: XCTestCase {

    private struct TestError: Error { }

    override func tearDown() {
        PersistenceBootstrap.restoreProductionCacheForTesting()
        super.tearDown()
    }

    func testInMemoryStoresAreReadyAndPreserveContextConfiguration() throws {
        let stores = try PersistenceBootstrap.makeInMemoryForTesting()

        let metadata = try stores.nativeCatalog.read { db in
            try NativeCatalogMetadata.fetchAll(db)
        }
        XCTAssertEqual(metadata.count, 1)
        XCTAssertEqual(metadata.first?.scope, NativeCatalogSchema.scope)

        for container in [stores.pokedexContainer, stores.userDataContainer] {
            XCTAssertEqual(container.persistentStoreCoordinator.persistentStores.count, 1)
            XCTAssertEqual(container.persistentStoreDescriptions.count, 1)
            XCTAssertEqual(container.persistentStoreDescriptions.first?.type, NSInMemoryStoreType)

            let context = container.viewContext
            XCTAssertEqual(context.concurrencyType, .mainQueueConcurrencyType)
            XCTAssertEqual(
                (context.mergePolicy as? NSMergePolicy)?.mergeType,
                .errorMergePolicyType
            )
            XCTAssertFalse(context.automaticallyMergesChangesFromParent)
            XCTAssertNil(context.undoManager)
            XCTAssertNil(context.transactionAuthor)
            XCTAssertFalse(context.retainsRegisteredObjects)
        }
    }

    func testViewContextsUseIndependentErrorMergePolicies() throws {
        let stores = try PersistenceBootstrap.makeInMemoryForTesting()
        let pokedexPolicy = try XCTUnwrap(
            stores.pokedexContainer.viewContext.mergePolicy as? NSMergePolicy
        )
        let userDataPolicy = try XCTUnwrap(
            stores.userDataContainer.viewContext.mergePolicy as? NSMergePolicy
        )

        XCTAssertEqual(pokedexPolicy.mergeType, .errorMergePolicyType)
        XCTAssertEqual(userDataPolicy.mergeType, .errorMergePolicyType)
        XCTAssertFalse(pokedexPolicy === userDataPolicy)
    }

    func testInMemoryStoresAreIsolatedBetweenBootstraps() throws {
        let first = try PersistenceBootstrap.makeInMemoryForTesting()
        let second = try PersistenceBootstrap.makeInMemoryForTesting()
        let firstCatalog = try XCTUnwrap(first.nativeCatalog as? DatabaseQueue)
        let secondCatalog = try XCTUnwrap(second.nativeCatalog as? DatabaseQueue)
        try firstCatalog.write { db in
            try db.execute(sql: "UPDATE catalogMetadata SET generationID = 'changed-in-first-store'")
        }
        let caughtPokemon = try JSONDecoder().decode(
            CaughtPokemon.self,
            from: Data(#"{"pokemonName":"Bulbasaur","formName":"Bulbasaur","index":1,"game":"national"}"#.utf8)
        )

        try first.userData.save(caughtPokemon)

        XCTAssertEqual(
            try first.userData.fetch(CaughtPokemon.self, filter: .init(game: .national)).count,
            1
        )
        XCTAssertTrue(
            try second.userData.fetch(CaughtPokemon.self, filter: .init(game: .national)).isEmpty
        )
        let secondGeneration = try second.nativeCatalog.read { db in
            try String.fetchOne(db, sql: "SELECT generationID FROM catalogMetadata")
        }
        XCTAssertEqual(secondGeneration, "isolated-test-generation")
        XCTAssertFalse(firstCatalog === secondCatalog)
    }

    @MainActor
    func testLegacyCaughtRecordsSurviveWritableStoreReopen() throws {
        let directory = try makeTemporaryDirectory()
        let url = directory.appendingPathComponent("UserData.sqlite")
        let modelURL = try XCTUnwrap(Bundle(for: Self.self).url(forResource: "HistoricalUserData", withExtension: "mom"))
        let model = try XCTUnwrap(NSManagedObjectModel(contentsOf: modelURL))
        try writeHistoricalCaughtRecords(model: model, url: url)

        XCTAssertTrue(FileManager.default.fileExists(atPath: url.path))
        for suffix in ["-wal", "-shm", "-journal"] {
            XCTAssertFalse(FileManager.default.fileExists(atPath: url.path + suffix))
        }
        let metadata = try NSPersistentStoreCoordinator.metadataForPersistentStore(
            ofType: NSSQLiteStoreType, at: url, options: nil
        )
        XCTAssertTrue(model.isConfiguration(withName: nil, compatibleWithStoreMetadata: metadata))

        let configuration = PersistenceBootstrap.Configuration(
            resolver: .bundle(.pokedexCore),
            pokedexStore: .inMemory,
            userDataStore: .sqlite(url),
            validatesBundledCatalog: false
        )
        let stores = try PersistenceBootstrap.make(configuration: configuration)
        XCTAssertEqual(stores.userDataContainer.persistentStoreCoordinator.persistentStores.map(\.url), [url])
        let redRecords = try stores.userData.fetch(CaughtPokemon.self, filter: .init(game: .red))
        let scarletRecords = try stores.userData.fetch(CaughtPokemon.self, filter: .init(game: .scarlet))
        XCTAssertEqual(redRecords.count, 1)
        XCTAssertEqual(scarletRecords.count, 1)
        let red = try XCTUnwrap(redRecords.first)
        let scarlet = try XCTUnwrap(scarletRecords.first)
        for (record, game) in [(red, Game.red), (scarlet, Game.scarlet)] {
            XCTAssertEqual(record.game, game)
            XCTAssertEqual(record.pokemonName, "Pikachu")
            XCTAssertEqual(record.formName, "Pikachu")
            XCTAssertEqual(record.index, 25)
        }
        XCTAssertEqual(try stores.userData.fetch(CaughtPokemon.self, filter: .init(game: .blue)), [])

        try stores.userData.remove(CaughtPokemon.self, filter: .init(caughtPokemon: scarlet))
        let container = stores.userDataContainer
        container.viewContext.reset()
        let coordinator = container.persistentStoreCoordinator
        try coordinator.remove(try XCTUnwrap(coordinator.persistentStores.first))

        let reloaded = try PersistenceBootstrap.make(configuration: configuration)
        XCTAssertEqual(try reloaded.userData.fetch(CaughtPokemon.self, filter: .init(game: .red)), [red])
        XCTAssertEqual(try reloaded.userData.fetch(CaughtPokemon.self, filter: .init(game: .scarlet)), [])
    }

    @MainActor
    private func writeHistoricalCaughtRecords(model: NSManagedObjectModel, url: URL) throws {
        let coordinator = NSPersistentStoreCoordinator(managedObjectModel: model)
        let store = try coordinator.addPersistentStore(
            ofType: NSSQLiteStoreType,
            configurationName: nil,
            at: url,
            options: [NSSQLitePragmasOption: ["journal_mode": "DELETE"]]
        )
        let context = NSManagedObjectContext(concurrencyType: .mainQueueConcurrencyType)
        context.persistentStoreCoordinator = coordinator
        let entity = try XCTUnwrap(model.entitiesByName["StoredCaughtPokemon"])
        for (game, index) in [("red", 0), ("scarlet", 35)] {
            let record = NSManagedObject(entity: entity, insertInto: context)
            record.setValue(game, forKey: "z_game")
            record.setValue(index, forKey: "i_gameIndex")
            record.setValue("Pikachu", forKey: "z_pokemonName")
            record.setValue("Pikachu", forKey: "z_formName")
            record.setValue(25, forKey: "z_index")
        }
        try context.save()
        context.reset()
        try coordinator.remove(store)
        XCTAssertTrue(coordinator.persistentStores.isEmpty)
    }

    func testTemporarySQLiteStoresUseCallerOwnedDirectory() throws {
        let directory = try makeTemporaryDirectory()
        let stores = try PersistenceBootstrap.makeTemporaryForTesting(directoryURL: directory)

        XCTAssertEqual(
            stores.pokedexContainer.persistentStoreDescriptions.first?.url,
            directory.appendingPathComponent("Pokedex.sqlite")
        )
        XCTAssertEqual(
            stores.userDataContainer.persistentStoreDescriptions.first?.url,
            directory.appendingPathComponent("UserData.sqlite")
        )
        XCTAssertTrue(FileManager.default.fileExists(atPath: directory.appendingPathComponent("Pokedex.sqlite").path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: directory.appendingPathComponent("UserData.sqlite").path))
    }

    func testMissingModelProducesStructuredError() {
        let configuration = PersistenceBootstrap.Configuration(
            resolver: .init(modelURL: { _ in nil }, resourceURL: { _, _ in nil }),
            pokedexStore: .inMemory,
            userDataStore: .inMemory,
            validatesBundledCatalog: false
        )

        assertBootstrapError(try PersistenceBootstrap.make(configuration: configuration)) {
            XCTAssertEqual($0.stage, .locatingModel)
            XCTAssertEqual($0.modelName, "Pokedex")
            XCTAssertEqual($0.recoveryContext, .verifyBundledResources)
            XCTAssertNil($0.underlyingError)
        }
    }

    func testInvalidModelProducesStructuredError() throws {
        let directory = try makeTemporaryDirectory()
        let invalidModelURL = directory.appendingPathComponent("Invalid.momd", isDirectory: true)
        try FileManager.default.createDirectory(at: invalidModelURL, withIntermediateDirectories: true)
        let configuration = PersistenceBootstrap.Configuration(
            resolver: .init(modelURL: { _ in invalidModelURL }, resourceURL: { _, _ in nil }),
            pokedexStore: .inMemory,
            userDataStore: .inMemory,
            validatesBundledCatalog: false
        )

        assertBootstrapError(try PersistenceBootstrap.make(configuration: configuration)) {
            XCTAssertEqual($0.stage, .loadingModel)
            XCTAssertEqual($0.modelURL, invalidModelURL)
        }
    }

    func testMissingMainDatabaseProducesStructuredError() {
        let bundleResolver = PersistenceBootstrap.ResourceResolver.bundle(.pokedexCore)
        let configuration = PersistenceBootstrap.Configuration(
            resolver: .init(
                modelURL: bundleResolver.modelURL,
                resourceURL: { _, _ in nil }
            ),
            pokedexStore: .bundledCatalog,
            userDataStore: .inMemory,
            validatesBundledCatalog: true
        )

        assertBootstrapError(try PersistenceBootstrap.make(configuration: configuration)) {
            XCTAssertEqual($0.stage, .locatingStore)
            XCTAssertEqual($0.resourceName, "Pokedex.sqlite")
            XCTAssertEqual(
                $0.generatedDatabaseSetupInstruction,
                "Run Scripts/pokedex-data-pipeline generate, then rebuild the app."
            )
        }
    }

    func testGeneratedCatalogResolvesFromPokedexCoreAndOpens() throws {
        let databaseURL = try XCTUnwrap(Bundle.pokedexCore.url(forResource: "Pokedex", withExtension: "sqlite"))
        XCTAssertTrue(FileManager.default.fileExists(atPath: databaseURL.path))
        let stores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let nativeCount = try stores.nativeCatalog.read { db in
            try Int.fetchOne(db, sql: "SELECT count(*) FROM pokemon") ?? 0
        }
        XCTAssertGreaterThan(nativeCount, 0)
    }

    func testMissingNativePairFailsBeforeWritableUserDataStoreOpens() throws {
        let directory = try makeTemporaryDirectory()
        let userDataURL = directory.appendingPathComponent("UserData.sqlite")
        let bundleResolver = PersistenceBootstrap.ResourceResolver.bundle(.pokedexCore)
        let configuration = PersistenceBootstrap.Configuration(
            resolver: .init(
                modelURL: bundleResolver.modelURL,
                resourceURL: { name, extensionName in
                    if name == "CatalogPair" && extensionName == "json" { return nil }
                    return bundleResolver.resourceURL(name, extensionName)
                }
            ),
            pokedexStore: .bundledCatalog,
            userDataStore: .sqlite(userDataURL),
            validatesBundledCatalog: true
        )

        assertBootstrapError(try PersistenceBootstrap.make(configuration: configuration)) {
            XCTAssertEqual($0.stage, .locatingStore)
            XCTAssertEqual($0.resourceName, "CatalogPair.json")
            XCTAssertEqual($0.recoveryContext, .verifyBundledResources)
        }
        XCTAssertFalse(FileManager.default.fileExists(atPath: userDataURL.path))
    }

    func testStandaloneGeneratedCatalogOpensReadOnlyWithoutSidecars() throws {
        let directory = try makeTemporaryDirectory()
        let resolver = PersistenceBootstrap.ResourceResolver.bundle(.pokedexCore)
        guard let bundledDatabaseURL = resolver.resourceURL("Pokedex", "sqlite") else {
            return XCTFail("The test bundle must contain Pokedex.sqlite")
        }
        guard let bundledNativeURL = resolver.resourceURL("PokemonReference", "sqlite"),
              let bundledPairURL = resolver.resourceURL("CatalogPair", "json") else {
            return XCTFail("The test bundle must contain a complete catalog pair")
        }
        let copiedDatabaseURL = directory.appendingPathComponent("Pokedex.sqlite")
        let copiedNativeURL = directory.appendingPathComponent("PokemonReference.sqlite")
        let copiedPairURL = directory.appendingPathComponent("CatalogPair.json")

        // Generated catalogs are checkpointed into DELETE mode, so they are self-contained without WAL/SHM files.
        try FileManager.default.copyItem(at: bundledDatabaseURL, to: copiedDatabaseURL)
        try FileManager.default.copyItem(at: bundledNativeURL, to: copiedNativeURL)
        try FileManager.default.copyItem(at: bundledPairURL, to: copiedPairURL)
        XCTAssertTrue(FileManager.default.fileExists(atPath: copiedDatabaseURL.path))
        for suffix in ["-wal", "-shm"] {
            XCTAssertFalse(FileManager.default.fileExists(atPath: copiedDatabaseURL.path + suffix))
        }

        let configuration = PersistenceBootstrap.Configuration(
            resolver: .init(
                modelURL: resolver.modelURL,
                resourceURL: { name, extensionName in
                    switch (name, extensionName) {
                    case ("Pokedex", "sqlite"):
                        return copiedDatabaseURL
                    case ("PokemonReference", "sqlite"):
                        return copiedNativeURL
                    case ("CatalogPair", "json"):
                        return copiedPairURL
                    default:
                        return resolver.resourceURL(name, extensionName)
                    }
                }
            ),
            pokedexStore: .bundledCatalog,
            userDataStore: .inMemory,
            validatesBundledCatalog: true
        )
        let stores = try PersistenceBootstrap.make(configuration: configuration)
        let description = try XCTUnwrap(stores.pokedexContainer.persistentStoreDescriptions.first)

        XCTAssertTrue(description.isReadOnly)
        XCTAssertEqual(
            try stores.pokedex.fetch(Pokemon.self, filter: .default(for: .national)).first?.name,
            "Bulbasaur"
        )
        XCTAssertFalse(
            try stores.pokedex.fetch(Pokemon.self, filter: .default(for: .scarlet)).isEmpty
        )
        for suffix in ["-wal", "-shm"] {
            XCTAssertFalse(FileManager.default.fileExists(atPath: copiedDatabaseURL.path + suffix))
        }
    }

    func testUncachedBundledCatalogOpensReadOnlyAndReturnsRepresentativeData() throws {
        let stores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let description = try XCTUnwrap(stores.pokedexContainer.persistentStoreDescriptions.first)

        XCTAssertTrue(description.isReadOnly)
        XCTAssertFalse(description.shouldMigrateStoreAutomatically)
        XCTAssertFalse(description.shouldInferMappingModelAutomatically)
        XCTAssertEqual(
            try stores.pokedex.fetch(Pokemon.self, filter: .default(for: .national)).first?.name,
            "Bulbasaur"
        )
        XCTAssertFalse(
            try stores.pokedex.fetch(Pokemon.self, filter: .default(for: .scarlet)).isEmpty
        )
    }

    func testBundledCatalogTestingFactoryUsesCallerOwnedUserDataDatabase() throws {
        let directory = try makeTemporaryDirectory()
        let stores = try PersistenceBootstrap.makeBundledCatalogForTesting(
            userDataDirectoryURL: directory
        )
        let catalogDescription = try XCTUnwrap(stores.pokedexContainer.persistentStoreDescriptions.first)
        let userDataDescription = try XCTUnwrap(stores.userDataContainer.persistentStoreDescriptions.first)

        XCTAssertTrue(catalogDescription.isReadOnly)
        XCTAssertFalse(userDataDescription.isReadOnly)
        XCTAssertEqual(
            userDataDescription.url?.standardizedFileURL,
            directory.appendingPathComponent("UserData.sqlite").standardizedFileURL
        )
        XCTAssertEqual(
            try stores.pokedex.fetch(Pokemon.self, filter: .default(for: .national)).first?.name,
            "Bulbasaur"
        )
        XCTAssertFalse(FileManager.default.fileExists(atPath: directory.appendingPathComponent("Pokedex.sqlite").path))
    }

    func testInvalidPresentSidecarProducesStructuredError() throws {
        let directory = try makeTemporaryDirectory()
        let resolver = PersistenceBootstrap.ResourceResolver.bundle(.pokedexCore)
        let configuration = PersistenceBootstrap.Configuration(
            resolver: .init(
                modelURL: resolver.modelURL,
                resourceURL: { name, extensionName in
                    if extensionName == "sqlite-wal" { return directory }
                    return resolver.resourceURL(name, extensionName)
                }
            ),
            pokedexStore: .bundledCatalog,
            userDataStore: .inMemory,
            validatesBundledCatalog: true
        )

        assertBootstrapError(try PersistenceBootstrap.make(configuration: configuration)) {
            XCTAssertEqual($0.stage, .inspectingStore)
            XCTAssertEqual($0.recoveryContext, .verifyBundledResources)
            XCTAssertNotNil($0.underlyingError)
        }
    }

    func testCorruptSQLitePropagatesPersistentStoreLoadFailure() throws {
        let directory = try makeTemporaryDirectory()
        let corruptStoreURL = directory.appendingPathComponent("Corrupt.sqlite")
        try Data("not a sqlite database".utf8).write(to: corruptStoreURL)
        let resolver = PersistenceBootstrap.ResourceResolver.bundle(.pokedexCore)
        let configuration = PersistenceBootstrap.Configuration(
            resolver: resolver,
            pokedexStore: .sqlite(corruptStoreURL),
            userDataStore: .inMemory,
            validatesBundledCatalog: false
        )

        assertBootstrapError(try PersistenceBootstrap.make(configuration: configuration)) {
            XCTAssertEqual($0.stage, .loadingStore)
            XCTAssertEqual($0.resourceURL, corruptStoreURL)
            XCTAssertNotNil($0.storeDescription)
            XCTAssertNotNil($0.underlyingError)
            XCTAssertFalse($0.localizedDescription.contains(directory.path))
        }
    }

    func testUnwritableStoreDirectoryProducesPreparationError() throws {
        let directory = try makeTemporaryDirectory()
        let fileURL = directory.appendingPathComponent("NotADirectory")
        try Data().write(to: fileURL)
        let storeURL = fileURL.appendingPathComponent("Pokedex.sqlite")
        let resolver = PersistenceBootstrap.ResourceResolver.bundle(.pokedexCore)
        let configuration = PersistenceBootstrap.Configuration(
            resolver: resolver,
            pokedexStore: .sqlite(storeURL),
            userDataStore: .inMemory,
            validatesBundledCatalog: false
        )

        assertBootstrapError(try PersistenceBootstrap.make(configuration: configuration)) {
            XCTAssertEqual($0.stage, .preparingStore)
            XCTAssertEqual($0.resourceURL, storeURL)
            XCTAssertNotNil($0.underlyingError)
        }
    }

    func testEmptyCatalogFailsRepresentativeDataValidation() throws {
        let directory = try makeTemporaryDirectory()
        let emptyStoreURL = directory.appendingPathComponent("Empty.sqlite")
        _ = try PersistenceBootstrap.make(configuration: .init(
            resolver: .bundle(.pokedexCore),
            pokedexStore: .sqlite(emptyStoreURL),
            userDataStore: .inMemory,
            validatesBundledCatalog: false
        ))
        let resolver = PersistenceBootstrap.ResourceResolver.bundle(.pokedexCore)
        let configuration = PersistenceBootstrap.Configuration(
            resolver: .init(
                modelURL: resolver.modelURL,
                resourceURL: { _, extensionName in
                    extensionName == "sqlite" ? emptyStoreURL : nil
                }
            ),
            pokedexStore: .bundledCatalog,
            userDataStore: .inMemory,
            validatesBundledCatalog: true
        )

        assertBootstrapError(try PersistenceBootstrap.make(configuration: configuration)) {
            XCTAssertEqual($0.stage, .validatingStore)
            XCTAssertNotNil($0.underlyingError)
        }
    }

    func testCacheReturnsSameStoresAndLoadsOnlyOnce() throws {
        let stores = try PersistenceBootstrap.makeInMemoryForTesting()
        var loadCount = 0
        let cache = PersistenceBootstrap.Cache {
            loadCount += 1
            return stores
        }

        XCTAssertTrue(try cache.load() === stores)
        XCTAssertTrue(try cache.load() === stores)
        XCTAssertEqual(loadCount, 1)
    }

    func testConcurrentCacheCallersWaitForSingleSynchronousLoad() throws {
        let stores = try PersistenceBootstrap.makeInMemoryForTesting()
        let queue = DispatchQueue(label: "PersistenceBootstrapTests", attributes: .concurrent)
        let group = DispatchGroup()
        var loadCount = 0
        let cache = PersistenceBootstrap.Cache {
            loadCount += 1
            return stores
        }
        let probe = ConcurrentCacheProbe(cache: cache)

        for _ in 0..<20 {
            group.enter()
            queue.async {
                defer { group.leave() }
                probe.loadAndRecord()
            }
        }
        guard runAssertionsAfterSuccessfulWait(
            group.wait(timeout: .now() + 5),
            onTimeout: { XCTFail("Concurrent cache callers did not finish within five seconds") },
            assertions: {
                XCTAssertEqual(probe.failureCount, 0)
                XCTAssertEqual(probe.distinctStoreCount, 1)
                XCTAssertEqual(loadCount, 1)
            }
        ) else {
            return
        }
    }

    func testConcurrentCacheTimeoutSkipsWorkerResultAssertions() {
        var failureRecorded = false
        var workerResultsRead = false

        let completed = runAssertionsAfterSuccessfulWait(
            .timedOut,
            onTimeout: { failureRecorded = true }
        ) {
            workerResultsRead = true
        }

        XCTAssertFalse(completed)
        XCTAssertTrue(failureRecorded)
        XCTAssertFalse(workerResultsRead)
    }

    func testCachePreservesFailureWithoutImplicitRetry() {
        var loadCount = 0
        let cache = PersistenceBootstrap.Cache {
            loadCount += 1
            throw TestError()
        }

        XCTAssertThrowsError(try cache.load())
        XCTAssertThrowsError(try cache.load())
        XCTAssertEqual(loadCount, 1)
    }

    func testProductionCacheCanBeIsolatedForSingletonTests() throws {
        let stores = try PersistenceBootstrap.makeInMemoryForTesting()
        PersistenceBootstrap.replaceProductionCacheForTesting(.init { stores })

        XCTAssertTrue(try PersistenceBootstrap.production() === stores)
        XCTAssertTrue(try PersistenceBootstrap.production() === stores)
    }

    func testUnavailableDataStorePropagatesThroughExistingThrowingBoundary() {
        let dataStore = DataStore(error: TestError())

        XCTAssertThrowsError(
            try dataStore.fetch(Pokemon.self, filter: .default(for: .national))
        ) { error in
            XCTAssertTrue(error is TestError)
        }
    }

    private func makeTemporaryDirectory() throws -> URL {
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        addTeardownBlock {
            try? FileManager.default.removeItem(at: directory)
        }
        return directory
    }

    private func assertBootstrapError<T>(
        _ expression: @autoclosure () throws -> T,
        assertions: (PersistenceBootstrapError) -> Void
    ) {
        XCTAssertThrowsError(try expression()) { error in
            guard let bootstrapError = error as? PersistenceBootstrapError else {
                return XCTFail("Expected PersistenceBootstrapError, received \(type(of: error))")
            }
            assertions(bootstrapError)
        }
    }
}
