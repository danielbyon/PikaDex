@testable import DatabasePipelineSupport
import CoreData
import PokedexCore
import SQLite3
import XCTest

final class CanonicalSnapshotTests: XCTestCase {
    func testCatalogItemGenerationUsesReviewedNumericValue() throws {
        XCTAssertEqual(try CatalogCoexistenceInputs.generation("1"), .i)
        XCTAssertEqual(try CatalogCoexistenceInputs.generation("9"), .ix)
        XCTAssertThrowsError(try CatalogCoexistenceInputs.generation("I"))
        XCTAssertThrowsError(try CatalogCoexistenceInputs.generation("10"))
    }

    func testItemPocketUsesLegacyGameAndGenerationKeys() {
        XCTAssertEqual(
            CatalogCoexistenceInputs.itemPocket(
                ["alphaSapphire": .items, "Generation VI": .berry],
                game: .alphaSapphire,
                itemGeneration: .ii
            ),
            .items
        )
        XCTAssertEqual(
            CatalogCoexistenceInputs.itemPocket(
                ["Generation VI": .berry], game: .alphaSapphire, itemGeneration: .ii
            ),
            .berry
        )
        XCTAssertEqual(
            CatalogCoexistenceInputs.itemPocket([:], game: .alphaSapphire, itemGeneration: .i),
            .items
        )
    }

    func testLegacyPriceMatchesCoreDataInt16Storage() {
        XCTAssertEqual(CatalogCoexistenceInputs.legacyPrice(50_000), -15_536)
        XCTAssertEqual(CatalogCoexistenceInputs.legacyPrice(125_000), -6_072)
    }

    func testLocationOrderingUsesLegacyRegionOrder() {
        let sinnoh = NativeLocation(
            id: 1, dataset: "national", region: Region.sinnoh.rawValue, name: "Lake Acuity",
            canonicalName: "lake acuity", nameIndex: 0, bulbapediaURL: nil, pokemonDBURL: nil
        )
        let hisui = NativeLocation(
            id: 2, dataset: "national", region: Region.hisui.rawValue, name: "Lake Acuity",
            canonicalName: "lake acuity", nameIndex: 1, bulbapediaURL: nil, pokemonDBURL: nil
        )

        XCTAssertTrue(CatalogCoexistenceInputs.locationComesBefore(sinnoh, hisui))
        XCTAssertFalse(CatalogCoexistenceInputs.locationComesBefore(hisui, sinnoh))
    }

    func testGrandUndergroundUsesLegacyBulbapediaLink() {
        let url = "https://bulbapedia.bulbagarden.net/wiki/Grand_Underground"
        for game in [Game.brilliantDiamond, .shiningPearl, .national] {
            XCTAssertEqual(CatalogCoexistenceInputs.locationBulbapediaURL(
                name: "Grand Underground", game: game, externalURL: nil
            ), url)
        }
        XCTAssertEqual(CatalogCoexistenceInputs.locationBulbapediaURL(
            name: "Route 1", game: .national, externalURL: "https://example.com/route-1"
        ), "https://example.com/route-1")
    }

    func testBerryFirmnessPreservesEmptyReviewedValueAsNil() throws {
        XCTAssertNil(try CatalogCoexistenceInputs.firmness("", itemName: "Roseli Berry"))
        XCTAssertEqual(try CatalogCoexistenceInputs.firmness("hard", itemName: "Oran Berry"), "hard")
        XCTAssertThrowsError(try CatalogCoexistenceInputs.firmness("soft-ish", itemName: "Oran Berry"))
    }

    func testReferenceExportIncludesCoexistenceEntitiesAndRelationships() throws {
        let relationships: [String: Set<String>] = [
            "StoredLocation": ["locationPokemon", "z_maps"],
            "StoredLocationMap": ["z_location"],
            "StoredLocationPokemon": ["z_location", "z_pokemon"],
            "StoredItem": ["bagInfo", "berryInfo"],
            "StoredBagItemInfo": ["z_item"],
            "StoredBerryItemInfo": ["z_item"]
        ]
        let entities = relationships.map { name, names in
            let record = CanonicalDatabaseSnapshot.Record(
                key: "\(name):fixture",
                attributes: [.init(name: "z_game", value: "string:sword")],
                relationships: names.sorted().map { .init(name: $0, targetKeys: ["target"]) }
            )
            return CanonicalDatabaseSnapshot.Entity(name: name, records: [record])
        }
        let snapshot = CanonicalDatabaseSnapshot(modelFingerprint: "model", datasets: ["sword"], entities: entities)
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("PikaDex-reference-export-\(UUID().uuidString)", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }

        try snapshot.exportReferenceRows(to: directory)

        for (name, expectedRelationships) in relationships {
            let url = directory.appendingPathComponent(name + ".jsonl")
            let data = try Data(contentsOf: url)
            let exported = try JSONDecoder().decode(CanonicalDatabaseSnapshot.Record.self, from: data)
            XCTAssertEqual(Set(exported.relationships.map(\.name)), expectedRelationships, name)
        }
    }

    func testComparisonUsesVersionedSemanticContentAndExactRowCounts() throws {
        let record = CanonicalDatabaseSnapshot.Record(
            key: "StoredPokemon:key",
            attributes: [.init(name: "z_game", value: "string:national")],
            relationships: []
        )
        let baseline = CanonicalDatabaseSnapshot(
            modelFingerprint: "model",
            datasets: ["national"],
            entities: [.init(name: "StoredPokemon", records: [record])]
        )
        let equal = try SemanticComparisonReport(baseline: baseline, candidate: baseline)
        XCTAssertTrue(equal.matches)
        XCTAssertTrue(equal.rowCountChanges.isEmpty)
        XCTAssertEqual(equal.snapshotSchemaVersion, 2)
        XCTAssertEqual(equal.baselineValidationIssueCount, 0)

        let drift = CanonicalDatabaseSnapshot(
            modelFingerprint: "model",
            datasets: ["national"],
            entities: [.init(name: "StoredPokemon", records: [])]
        )
        let changed = try SemanticComparisonReport(baseline: baseline, candidate: drift)
        XCTAssertFalse(changed.matches)
        XCTAssertEqual(changed.rowCountChanges.first?.baseline, 1)
        XCTAssertEqual(changed.rowCountChanges.first?.candidate, 0)

        let invalidButEqual = SemanticComparisonReport(
            baselineDigest: "same",
            candidateDigest: "same",
            baselineRowCounts: ["StoredPokemon": 1],
            candidateRowCounts: ["StoredPokemon": 1],
            baselineEntityDigests: ["StoredPokemon": "entity-same"],
            candidateEntityDigests: ["StoredPokemon": "entity-same"],
            baselineValidationIssueCount: 2,
            candidateValidationIssueCount: 3
        )
        XCTAssertTrue(invalidButEqual.matches)
        XCTAssertEqual(invalidButEqual.candidateValidationIssueCount, 3)
        XCTAssertTrue(invalidButEqual.semanticEntityChanges.isEmpty)
    }

    func testSnapshotBuilderRejectsCorruptSQLiteBeforeCoreDataCompatibilityChecks() throws {
        let database = FileManager.default.temporaryDirectory
            .appendingPathComponent("PikaDex-corrupt-candidate-\(UUID().uuidString).sqlite")
        defer { try? FileManager.default.removeItem(at: database) }
        try Data("not a SQLite database".utf8).write(to: database)

        XCTAssertThrowsError(try CanonicalSnapshotBuilder.build(databaseURL: database)) {
        XCTAssertTrue(
            String(describing: $0).contains("SQLite integrity_check"),
            String(describing: $0)
        )
        }
    }

    func testCacheCandidateFailureDistinguishesMalformedStoresFromInfrastructureErrors() {
        let candidateFormatCodes: [Int32] = [SQLITE_ERROR, SQLITE_CORRUPT, SQLITE_SCHEMA, SQLITE_FORMAT, SQLITE_NOTADB]
        for code in candidateFormatCodes {
            let error = NSError(domain: "NSSQLiteErrorDomain", code: Int(code))
            XCTAssertEqual(
                CanonicalSnapshotBuilder.cacheCandidateFailure(error, operation: "test").exitCode,
                6,
                "SQLite result code \(code) should reject only the cached candidate"
            )
            XCTAssertEqual(
                SQLiteDatabase.databaseFailure("test", code: code, cacheCandidate: true).exitCode,
                6,
                "SQLite database access code \(code) should reject only the cached candidate"
            )
        }

        let infrastructureCodes: [Int32] = [
            SQLITE_BUSY, SQLITE_LOCKED, SQLITE_NOMEM, SQLITE_IOERR, SQLITE_FULL,
            SQLITE_CANTOPEN, SQLITE_PROTOCOL, SQLITE_CONSTRAINT, SQLITE_MISUSE, SQLITE_WARNING
        ]
        for code in infrastructureCodes {
            let error = NSError(domain: "NSSQLiteErrorDomain", code: Int(code))
            XCTAssertEqual(
                CanonicalSnapshotBuilder.cacheCandidateFailure(error, operation: "test").exitCode,
                7,
                "SQLite result code \(code) should remain an infrastructure failure"
            )
            XCTAssertEqual(
                SQLiteDatabase.databaseFailure("test", code: code, cacheCandidate: true).exitCode,
                7,
                "SQLite database access code \(code) should remain an infrastructure failure"
            )
        }

        let nestedFormatError = NSError(
            domain: "WrapperErrorDomain",
            code: 1,
            userInfo: [NSUnderlyingErrorKey: NSError(domain: "NSSQLiteErrorDomain", code: Int(SQLITE_CORRUPT))]
        )
        XCTAssertEqual(
            CanonicalSnapshotBuilder.cacheCandidateFailure(nestedFormatError, operation: "test").exitCode,
            6
        )

        let posixError = NSError(domain: "NSPOSIXErrorDomain", code: 5)
        XCTAssertEqual(
            CanonicalSnapshotBuilder.cacheCandidateFailure(posixError, operation: "test").exitCode,
            7
        )
        XCTAssertEqual(
            CanonicalSnapshotBuilder.cacheCandidateFailure(
                NSError(domain: NSCocoaErrorDomain, code: NSPersistentStoreOperationError),
                operation: "test"
            ).exitCode,
            7,
            "Unclassified Core Data store-operation failures should remain infrastructure failures"
        )
        XCTAssertEqual(
            CanonicalSnapshotBuilder.cacheCandidateFailure(NSError(domain: "UnknownDomain", code: 1), operation: "test").exitCode,
            7
        )
    }

    func testCacheCandidateBuilderRejectsValidSQLiteWithoutCatalogSchema() throws {
        let database = FileManager.default.temporaryDirectory
            .appendingPathComponent("PikaDex-wrong-schema-candidate-\(UUID().uuidString).sqlite")
        defer { try? FileManager.default.removeItem(at: database) }

        var handle: OpaquePointer?
        let openStatus = sqlite3_open(database.path, &handle)
        XCTAssertEqual(openStatus, SQLITE_OK)
        guard let handle else {
            XCTFail("SQLite did not open the candidate fixture")
            return
        }
        let schemaStatus = sqlite3_exec(handle, "CREATE TABLE unrelated (value INTEGER)", nil, nil, nil)
        let closeStatus = sqlite3_close(handle)
        XCTAssertEqual(schemaStatus, SQLITE_OK)
        XCTAssertEqual(closeStatus, SQLITE_OK)

        XCTAssertThrowsError(try CanonicalSnapshotBuilder.buildCacheCandidate(databaseURL: database)) {
            guard let pipelineError = $0 as? PipelineError else {
                XCTFail("Expected a classified cache-candidate error, got \($0)")
                return
            }
            XCTAssertEqual(pipelineError.exitCode, 6, String(describing: pipelineError))
        }
    }

    func testCacheCandidateBuilderReadsTheBundledCatalogReadOnly() throws {
        guard let database = Bundle.pokedexCore.url(forResource: "Pokedex", withExtension: "sqlite") else {
            throw XCTSkip("The cache candidate snapshot requires the generated catalog resource.")
        }

        let (snapshot, _) = try CanonicalSnapshotBuilder.buildCacheCandidate(databaseURL: database)

        XCTAssertFalse(snapshot.modelFingerprint.isEmpty)
        XCTAssertFalse(snapshot.entities.isEmpty)
    }

    func testValidationIssuesHaveStableOrdering() throws {
        let snapshot = CanonicalDatabaseSnapshot(modelFingerprint: "model", datasets: [], entities: [])
        let report = try DatabaseValidationReport(
            databaseRole: "candidate",
            snapshot: snapshot,
            issues: [
                .init(code: "z", entity: "B", key: "2", message: "last"),
                .init(code: "a", entity: "A", key: "1", message: "first")
            ]
        )
        XCTAssertEqual(report.issues.map(\.code), ["a", "z"])
        XCTAssertFalse(report.passed)

        let warningOnly = try DatabaseValidationReport(
            databaseRole: "baseline",
            snapshot: snapshot,
            issues: [.init(severity: .warning, code: "legacy", entity: "A", key: "1", message: "accepted")]
        )
        XCTAssertTrue(warningOnly.passed)
    }

    func testBaselineAwareValidationAllowsSharedWarningsAndRejectsNewOrEscalatedErrors() throws {
        let snapshot = CanonicalDatabaseSnapshot(modelFingerprint: "model", datasets: [], entities: [])
        let warning = ValidationIssue(
            severity: .warning,
            code: "legacy",
            entity: "StoredPokemon",
            key: "same",
            message: "Baseline anomaly"
        )
        let compatible = try SemanticComparisonReport(
            baseline: snapshot,
            candidate: snapshot,
            baselineIssues: [warning],
            candidateIssues: [warning]
        )
        XCTAssertTrue(compatible.validationCompatible)
        XCTAssertTrue(compatible.newErrors.isEmpty)

        let escalated = ValidationIssue(
            severity: .error,
            code: warning.code,
            entity: warning.entity,
            key: warning.key,
            message: warning.message
        )
        let incompatible = try SemanticComparisonReport(
            baseline: snapshot,
            candidate: snapshot,
            baselineIssues: [warning],
            candidateIssues: [escalated, .init(code: "new", entity: "A", key: "2", message: "New error")]
        )
        XCTAssertFalse(incompatible.validationCompatible)
        XCTAssertEqual(incompatible.severityIncreases.count, 1)
        XCTAssertEqual(incompatible.newErrors.map(\.code), ["new"])
    }

    func testSemanticDifferenceSummaryNamesChangedDomainFields() throws {
        let baselineRecord = CanonicalDatabaseSnapshot.Record(
            key: "pokemon",
            attributes: [.init(name: "z_name", value: "string:Old")],
            relationships: []
        )
        let candidateRecord = CanonicalDatabaseSnapshot.Record(
            key: "pokemon",
            attributes: [.init(name: "z_name", value: "string:New")],
            relationships: []
        )
        let baseline = CanonicalDatabaseSnapshot(
            modelFingerprint: "model",
            datasets: [],
            entities: [.init(name: "StoredPokemon", records: [baselineRecord])]
        )
        let candidate = CanonicalDatabaseSnapshot(
            modelFingerprint: "model",
            datasets: [],
            entities: [.init(name: "StoredPokemon", records: [candidateRecord])]
        )
        let report = try SemanticComparisonReport(
            baseline: baseline,
            candidate: candidate,
            baselineIssues: [],
            candidateIssues: []
        )
        XCTAssertEqual(report.semanticDifferences.first?.entity, "StoredPokemon")
        XCTAssertEqual(report.semanticDifferences.first?.changedAttributes.first?.name, "z_name")
    }

    func testHumanValidationSummaryIsDeterministicAndPathFree() throws {
        let snapshot = CanonicalDatabaseSnapshot(
            modelFingerprint: "model",
            datasets: ["national"],
            entities: [.init(name: "StoredPokemon", records: [])]
        )
        let report = try DatabaseValidationReport(databaseRole: "candidate", snapshot: snapshot, issues: [])
        let directory = FileManager.default.temporaryDirectory
            .appendingPathComponent("PipelineSummaryTests-\(UUID().uuidString)")
        let first = directory.appendingPathComponent("first.txt")
        let second = directory.appendingPathComponent("second.txt")
        defer { try? FileManager.default.removeItem(at: directory) }

        try PipelineIO.writeValidationSummary(report, to: first)
        try PipelineIO.writeValidationSummary(report, to: second)

        let firstData = try Data(contentsOf: first)
        XCTAssertEqual(firstData, try Data(contentsOf: second))
        let text = String(decoding: firstData, as: UTF8.self)
        XCTAssertFalse(text.contains(directory.path))
        XCTAssertFalse(text.contains("timestamp"))
    }

    func testStableKeySchemaCoversEveryCatalogEntity() {
        XCTAssertEqual(
            Set(CanonicalSnapshotBuilder.stableKeyComponents.keys),
            [
                "StoredAbility", "StoredBagItemInfo", "StoredBerryItemInfo", "StoredEvolution",
                "StoredItem", "StoredLearnsetEntry", "StoredLocation", "StoredLocationMap",
                "StoredLocationPokemon", "StoredMachine", "StoredMove", "StoredPokedexNumbers",
                "StoredPokemon", "StoredPokemonForm", "StoredStats"
            ]
        )
    }

    func testSnapshotSchemaExcludesOnlyCoupledAbilityLookupCaches() {
        XCTAssertEqual(
            CanonicalSnapshotBuilder.excludedDerivedAttributes,
            [
                "StoredAbility": ["z_index"],
                "StoredPokemonForm": [
                    "i_hiddenAbilityIndex",
                    "i_primaryAbilityIndex",
                    "i_secondaryAbilityIndex"
                ]
            ]
        )
        XCTAssertFalse(
            CanonicalSnapshotBuilder.excludedDerivedAttributes["StoredPokemon", default: []]
                .contains("z_spriteName")
        )
    }

    @MainActor
    func testStaleAbilityCacheChangesProductionLookupButPreservesSemanticDigest() throws {
        let url = try makeAbilityCatalog()
        let (before, originalIssues) = try CanonicalSnapshotBuilder.build(databaseURL: url)
        XCTAssertTrue(originalIssues.isEmpty, "\(originalIssues)")
        let formKey = try XCTUnwrap(before.entities.first { $0.name == "StoredPokemonForm" }?.records.first {
            $0.attributes.contains(.init(name: "z_game", value: "string:\(Game.sword.rawValue)"))
        }?.key)

        try withAbilityStore(url) { context in
            XCTAssertEqual(try matchingForms("A", in: context), ["Example"])
            XCTAssertEqual(try matchingForms("B", in: context), [])
            try swordForm(in: context).i_primaryAbilityIndex = 7
            try context.save()
        }
        try withAbilityStore(url) { context in
            XCTAssertEqual(try matchingForms("A", in: context), [])
            XCTAssertEqual(try matchingForms("B", in: context), ["Example"])
        }
        let (after, issues) = try CanonicalSnapshotBuilder.buildCacheCandidate(databaseURL: url)
        XCTAssertEqual(before.entities, after.entities)
        XCTAssertEqual(try before.digest(), try after.digest())
        XCTAssertEqual(issues, [.init(code: "invalid_ability_slot_index", entity: "StoredPokemonForm",
            key: formKey, message: "primary slot expected unique index number:0 for A, observed 7")])
        XCTAssertFalse(try DatabaseValidationReport(databaseRole: "candidate", snapshot: after, issues: issues).passed)
    }

    @MainActor
    func testAbsentAndPresentAbilitySlotsRequireTheirOwnIndices() throws {
        let url = try makeAbilityCatalog()
        try withAbilityStore(url) { context in
            let form = try swordForm(in: context)
            form.i_primaryAbilityIndex = -1
            form.i_hiddenAbilityIndex = 0
            try context.save()
        }
        let (_, issues) = try CanonicalSnapshotBuilder.build(databaseURL: url)
        XCTAssertEqual(issues.map(\.message), [
            "hidden slot expected -1 for an absent ability, observed 0",
            "primary slot expected unique index number:0 for A, observed -1"
        ])
    }

    @MainActor
    func testUnreferencedAbilitiesMustHaveUniqueNonnegativeIndices() throws {
        let url = try makeAbilityCatalog()
        try withAbilityStore(url) { context in
            try ability("C", in: context).index = 7
            try ability("D", in: context).index = -2
            try context.save()
        }
        let (snapshot, issues) = try CanonicalSnapshotBuilder.build(databaseURL: url)
        let records = try XCTUnwrap(snapshot.entities.first { $0.name == "StoredAbility" }).records
        for name in ["B", "C", "D"] {
            let key = try XCTUnwrap(records.first { $0.attributes.contains(.init(name: "z_name", value: "string:\(name)")) }).key
            let issue = try XCTUnwrap(issues.first { $0.key == key })
            XCTAssertEqual(issue.code, name == "D" ? "invalid_ability_index" : "duplicate_ability_index")
            XCTAssertEqual(issue.severity, .error)
        }
        XCTAssertEqual(issues.count, 3)
    }

    @MainActor
    func testConsistentPermutationPassesAndSwappingOnlySlotCachesFails() throws {
        let url = try makeAbilityCatalog()
        try withAbilityStore(url) { context in
            let form = try swordForm(in: context)
            form.secondaryAbility = try ability("B", in: context)
            form.hiddenAbility = form.primaryAbility
            try context.save()
            // A occupies two slots, but the production fetch returns the form once.
            XCTAssertEqual(try matchingForms("A", in: context), ["Example"])
        }
        let (original, originalIssues) = try CanonicalSnapshotBuilder.build(databaseURL: url)
        XCTAssertTrue(originalIssues.isEmpty)
        try withAbilityStore(url) { context in
            let form = try swordForm(in: context)
            try ability("A", in: context).index = 7
            try ability("B", in: context).index = 0
            form.i_primaryAbilityIndex = 7
            form.i_secondaryAbilityIndex = 0
            form.i_hiddenAbilityIndex = 7
            try context.save()
        }
        let (permuted, permutedIssues) = try CanonicalSnapshotBuilder.build(databaseURL: url)
        XCTAssertEqual(original, permuted)
        XCTAssertTrue(permutedIssues.isEmpty, "\(permutedIssues)")
        try withAbilityStore(url) { context in
            let form = try swordForm(in: context)
            form.i_primaryAbilityIndex = 0
            form.i_secondaryAbilityIndex = 7
            try context.save()
            for name in ["A", "B"] {
                XCTAssertEqual(try matchingForms(name, in: context), ["Example"])
            }
        }
        let (swapped, issues) = try CanonicalSnapshotBuilder.build(databaseURL: url)
        XCTAssertEqual(swapped, original)
        XCTAssertEqual(issues.map(\.message), [
            "primary slot expected unique index number:7 for A, observed 0",
            "secondary slot expected unique index number:0 for B, observed 7"
        ])
    }

    /// A minimal catalog with every required dataset. Only Sword has an ability relationship.
    @MainActor
    private func makeAbilityCatalog() throws -> URL {
        let directory = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        addTeardownBlock { try FileManager.default.removeItem(at: directory) }
        let url = directory.appendingPathComponent("catalog.sqlite")
        try withAbilityStore(url) { context in
            func insert(_ entity: String) -> NSManagedObject {
                NSEntityDescription.insertNewObject(forEntityName: entity, into: context)
            }
            for (name, index) in [("A", 0), ("B", 7), ("C", 8), ("D", 9)] {
                let ability = try XCTUnwrap(insert("StoredAbility") as? StoredAbility)
                ability.name = name
                ability.index = index
                ability.z_generationIntroduced = 3
                ability.z_bulbapediaURL = "https://example.org/ability"
                ability.z_pokemonDBURL = "https://example.org/ability"
            }
            for game in Game.allDatasets {
                for entity in ["StoredItem", "StoredMove", "StoredPokemon"] {
                    let object = insert(entity)
                    object.setValue("example", forKey: "z_canonicalName")
                    object.setValue(game.rawValue, forKey: "z_game")
                    object.setValue(game.databaseIndex, forKey: "i_gameIndex")
                    if let pokemon = object as? StoredPokemon {
                        let form = try XCTUnwrap(insert("StoredPokemonForm") as? StoredPokemonForm)
                        form.game = game
                        form.name = "Example"
                        form.z_pokemon = pokemon
                        form.z_baseStats = try XCTUnwrap(insert("StoredStats") as? StoredStats)
                        form.z_evYield = try XCTUnwrap(insert("StoredStats") as? StoredStats)
                        if game == .sword { form.primaryAbility = try ability("A", in: context) }
                    }
                }
            }
            try context.save()
        }
        return url
    }

    @MainActor
    private func withAbilityStore(_ url: URL, body: (NSManagedObjectContext) throws -> Void) throws {
        let modelURL = try XCTUnwrap(Bundle.pokedexCore.url(forResource: "Pokedex", withExtension: "momd"))
        let model = try XCTUnwrap(NSManagedObjectModel(contentsOf: modelURL))
        let coordinator = NSPersistentStoreCoordinator(managedObjectModel: model)
        let store = try coordinator.addPersistentStore(ofType: NSSQLiteStoreType, configurationName: nil, at: url,
                                                       options: [NSSQLitePragmasOption: ["journal_mode": "DELETE"]])
        let context = NSManagedObjectContext(concurrencyType: .mainQueueConcurrencyType)
        context.persistentStoreCoordinator = coordinator
        try body(context)
        try coordinator.remove(store)
    }

    private func ability(_ name: String, in context: NSManagedObjectContext) throws -> StoredAbility {
        let request = AbilityFilter(game: .sword, query: .exact(name)).makeFetchRequest()
        return try XCTUnwrap(context.fetch(request).first)
    }

    private func swordForm(in context: NSManagedObjectContext) throws -> StoredPokemonForm {
        let request: NSFetchRequest<StoredPokemonForm> = StoredPokemonForm.fetchRequest()
        request.predicate = NSPredicate(format: "z_game == %@", Game.sword.rawValue)
        return try XCTUnwrap(context.fetch(request).first)
    }

    private func matchingForms(_ name: String, in context: NSManagedObjectContext) throws -> [String] {
        let value = Ability(result: try ability(name, in: context))
        let request = AbilityPokemonFormFilter(ability: value, game: .sword).makeFetchRequest()
        return try context.fetch(request).map(\.name)
    }

    func testDuplicateDetectionUsesExplicitStableKeys() {
        let record = CanonicalDatabaseSnapshot.Record(key: "same", attributes: [], relationships: [])
        let issues = CanonicalSnapshotBuilder.duplicateStableKeyIssues(
            entity: "StoredPokemon",
            records: [record, record]
        )
        XCTAssertEqual(issues.map(\.code), ["duplicate_stable_key"])
        XCTAssertEqual(issues.map(\.severity), [.warning])
        XCTAssertTrue(issues[0].message.contains("2 records"))
    }

    func testDatasetCoverageRequiresNationalAndEveryReleasedGame() {
        let requiredEntities = ["StoredItem", "StoredMove", "StoredPokemon", "StoredPokemonForm"]
        let records = Game.allDatasets.map { game in
            CanonicalDatabaseSnapshot.Record(
                key: game.rawValue,
                attributes: [.init(name: "z_game", value: "string:\(game.rawValue)")],
                relationships: []
            )
        }
        let complete = requiredEntities.map {
            CanonicalDatabaseSnapshot.Entity(name: $0, records: records)
        }
        XCTAssertTrue(CanonicalSnapshotBuilder.datasetCoverageIssues(entities: complete).isEmpty)

        let withoutNational: [CanonicalDatabaseSnapshot.Entity] = complete.map { entity in
            CanonicalDatabaseSnapshot.Entity(
                name: entity.name,
                records: entity.records.filter { $0.key != Game.national.rawValue }
            )
        }
        let issues = CanonicalSnapshotBuilder.datasetCoverageIssues(entities: withoutNational)
        XCTAssertEqual(issues.count, requiredEntities.count)
        XCTAssertEqual(Set(issues.map { $0.key }), [Game.national.rawValue])
    }
}
