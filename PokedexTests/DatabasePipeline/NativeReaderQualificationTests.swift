import CryptoKit
import CoreData
import Foundation
import GRDB
@testable import DatabasePipelineSupport
@testable import PokedexCore
import SQLiteData
import XCTest

final class NativeReaderQualificationTests: XCTestCase {
    func testOrderedTieGroupsPreserveGroupOrderAndRowFrequency() {
        struct Row: Hashable {
            let sortGroup: Int
            let value: String
        }

        let first = Row(sortGroup: 0, value: "first")
        let second = Row(sortGroup: 0, value: "second")
        let final = Row(sortGroup: 1, value: "final")
        let legacy = [first, second, first, final]

        XCTAssertTrue(NativeCatalogQualification.orderedTieGroupsMatch(
            [second, first, first, final], legacy, orderKey: \.sortGroup
        ))
        XCTAssertFalse(NativeCatalogQualification.orderedTieGroupsMatch(
            [first, second, second, final], legacy, orderKey: \.sortGroup
        ))
        XCTAssertFalse(NativeCatalogQualification.orderedTieGroupsMatch(
            [final, first, second, first], legacy, orderKey: \.sortGroup
        ))
    }

    func testDanglingPokemonReferenceIsNotEquivalentToNull() throws {
        let names = [1: "Pikachu"]

        XCTAssertNil(try NativeCatalogQualification.resolvePokemonName(nil, from: names))
        XCTAssertEqual(try NativeCatalogQualification.resolvePokemonName(1, from: names), "Pikachu")
        XCTAssertThrowsError(try NativeCatalogQualification.resolvePokemonName(2, from: names))
    }

    func testOrderedTypeMatchesRequireNationalNumbersAndPreserveZero() async throws {
        let queue = try DatabaseQueue()
        try NativeCatalogSchema.migrator().migrate(queue)
        try await queue.write { db in
            try db.execute(sql: """
                INSERT INTO dataset VALUES ('sword',30),('shield',31);
                INSERT INTO pokemon VALUES
                  (1,'sword',423,'Gastrodon','gastrodon',4,'Water','Ground',1,'Medium',NULL,'[]','url','url',2,'sprite'),
                  (2,'sword',195,'Quagsire','quagsire',2,'Water','Ground',1,'Medium',NULL,'[]','url','url',2,'sprite'),
                  (3,'shield',195,'Quagsire','quagsire',2,'Water','Ground',1,'Medium',NULL,'[]','url','url',1,'sprite');
                INSERT INTO pokemonForm VALUES
                  (1,1,1,'East Sea','Sea','Slug','Entry','Water','Ground',1,1,'Blue',1,1),
                  (2,1,0,'West Sea','Sea','Slug','Entry','Water','Ground',1,1,'Pink',1,1),
                  (3,2,0,'Quagsire','Fish','Fish','Entry','Water','Ground',1,1,'Blue',1,1),
                  (4,2,1,'Single','Fish','Fish','Entry','Water',NULL,1,1,'Blue',1,1),
                  (5,3,0,'Quagsire','Fish','Fish','Entry','Water','Ground',1,1,'Blue',1,1);
                INSERT INTO pokedexNumber VALUES (1,'national',423),(2,'national',0),(2,'galar',12);
                """)
        }
        let catalog = PokemonReferenceQueries(reader: queue)
        let rows = try await catalog.matchingForms(game: .sword, primary: .water, secondary: .ground)
        XCTAssertEqual(rows.map(\.formName), ["Quagsire", "West Sea", "East Sea"])
        XCTAssertEqual(rows.map(\.number), [0, 423, 423])
        XCTAssertEqual(rows.map(\.ordinal), [0, 0, 1])
        XCTAssertEqual(rows.last?.sprite, "423-East-Sea-menusprite")
        let reversed = try await catalog.matchingForms(game: .sword, primary: .ground, secondary: .water)
        XCTAssertTrue(reversed.isEmpty)
        do {
            _ = try await catalog.matchingForms(game: .shield, primary: .water, secondary: .ground)
            XCTFail("A matching form without its National number must fail the read")
        } catch NativeCatalogError.validation {
            // A missing number must remain distinguishable from a valid zero.
        }
        try await queue.write { db in
            try db.execute(sql: "UPDATE pokemonForm SET name = '' WHERE id = 1")
        }
        do {
            _ = try await catalog.matchingForms(game: .sword, primary: .water, secondary: .ground)
            XCTFail("An incomplete form must fail the whole result")
        } catch NativeCatalogError.validation {
            // Returning only the valid rows would conceal a corrupt catalog.
        }
    }

    func testOrderedTypeMatchesInPackagedCatalog() async throws {
        let bundle = Bundle.pokedexCore
        let reader = try NativeCatalogReader.openPair(
            legacyURL: XCTUnwrap(bundle.url(forResource: "Pokedex", withExtension: "sqlite")),
            nativeURL: XCTUnwrap(bundle.url(forResource: "PokemonReference", withExtension: "sqlite")),
            descriptorURL: XCTUnwrap(bundle.url(forResource: "CatalogPair", withExtension: "json"))
        )
        defer { try? reader.close() }
        let queries = PokemonReferenceQueries(reader: reader)
        for (game, first, second) in [(Game.sword, PokemonType.water, PokemonType.ground),
                                      (.sword, .ground, .water), (.national, .fire, .flying)] {
            let matches = try await queries.matchingForms(game: game, primary: first, secondary: second)
            let expected = try await reader.read { db in
                try Row.fetchAll(db, sql: """
                    SELECT p.speciesIndex, f.ordinal, n.number, p.name, f.name
                    FROM pokemon p JOIN pokemonForm f ON p.id = f.pokemonID
                    JOIN pokedexNumber n ON n.pokemonID = p.id AND n.dexKind = 'national'
                    WHERE p.dataset = ? AND f.primaryType = ? AND f.secondaryType = ?
                    ORDER BY p.speciesIndex, f.ordinal
                    """, arguments: [game.rawValue, first.rawValue, second.rawValue]).map { row in
                        PokemonReferenceQueries.TypeMatch(
                            game: game, speciesIndex: row[0], ordinal: row[1], number: row[2],
                            pokemonName: row[3], formName: row[4], primary: first, secondary: second
                        )
                    }
            }
            XCTAssertEqual(matches, expected)
            if game == .sword && first == .water {
                let forms = matches.filter { $0.pokemonName == "Gastrodon" }.map(\.formName)
                XCTAssertEqual(Set(forms), ["West Sea Form", "East Sea Form"])
            }
        }
    }

    func testRepeatedAbilitySlotsReturnOneOrderedFormAndZeroDexNumber() throws {
        let queue = try DatabaseQueue()
        try NativeCatalogSchema.migrator().migrate(queue)
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO dataset VALUES ('sword',30);
                INSERT INTO pokemon VALUES
                  (7,'sword',109,'Koffing','koffing',1,'Poison',NULL,1,'Medium',NULL,'[]','url','url',1,'109-menusprite');
                INSERT INTO pokemonForm VALUES
                  (12,7,0,'Koffing','Koffing','Gas','Entry','Poison',NULL,1,1,'Purple',1,1);
                INSERT INTO ability VALUES ('Neutralizing Gas','neutralizing gas',8,'url','url');
                INSERT INTO formAbility VALUES (12,'primary','Neutralizing Gas'), (12,'hidden','Neutralizing Gas');
                INSERT INTO pokedexNumber VALUES (7,'galar',0);
                INSERT INTO formStats VALUES (12,'evYield',0,0,1,0,0,0),(12,'baseStats',40,65,95,60,45,35);
                """)
        }
        let queries = PokemonReferenceQueries(reader: queue)
        let name = try queries.ability(named: "Neutralizing Gas")
        let rows = try queries.members(game: "sword", ability: name)
        XCTAssertEqual(rows.count, 1)
        XCTAssertEqual(rows.first?.numbers, ["galar": 0])
        XCTAssertEqual(rows.first?.ordinal, 0)
        XCTAssertTrue(try queries.members(game: "scarlet", ability: name).isEmpty)
        let list = try queries.list(game: "sword", dex: "galar", search: "FFI")
        XCTAssertEqual(list.map(\.name), ["Koffing"])
        XCTAssertTrue(try queries.list(game: "sword", dex: "national", search: "Koffing").isEmpty)
        let detail = try XCTUnwrap(queries.forms(game: "sword", name: "Koffing").first)
        XCTAssertEqual(detail.slots, ["primary": name, "hidden": name])
        XCTAssertEqual(detail.base.defense, 95)
        XCTAssertEqual(detail.ev.defense, 1)
        try queue.write { try $0.execute(sql: "DELETE FROM formStats WHERE role = 'baseStats'") }
        XCTAssertThrowsError(try queries.forms(game: "sword", name: "Koffing"))
    }

    func testSixCatalogFamiliesKeepLegacyOrderingAndOptionalValues() throws {
        let queue = try DatabaseQueue()
        try NativeCatalogSchema.migrator().migrate(queue)
        try queue.write { try $0.execute(sql: Self.coexistenceFixture) }

        let queries = NativeCatalogQueries(reader: queue)
        let locations = try queries.locations(for: .sword)
        XCTAssertEqual(locations.map(\.name), ["Zeta Road", "Alpha Cave"])

        let zeta = try XCTUnwrap(locations.first)
        XCTAssertEqual(try queries.maps(for: zeta).map(\.areaName), ["Cave", "Forest"])
        let atZeta = try queries.encounters(at: zeta)
        XCTAssertEqual(atZeta.map(\.area), ["Cave", "Tall Grass", "Tall Grass"])
        XCTAssertEqual(atZeta.compactMap(\.pokemonID), [2, 2, 1])
        XCTAssertEqual(atZeta[0].detail, "in cave")
        XCTAssertEqual(atZeta[0].levelHigh, 8)
        XCTAssertNil(atZeta[0].timeOfDay)
        XCTAssertNil(atZeta[1].detail)
        XCTAssertNil(atZeta[1].levelHigh)
        XCTAssertNil(atZeta[1].timeOfDay)

        let forBulbasaur = try queries.encounters(for: 2, in: .sword)
        XCTAssertEqual(forBulbasaur.map(\.locationID), [2, 1, 1])

        let items = try queries.items(for: .sword)
        XCTAssertEqual(items.map(\.name), ["Oran Berry", "Potion"])
        let potion = try XCTUnwrap(queries.item(named: "Potion", in: .sword))
        let bag = try XCTUnwrap(queries.bagDetails(for: potion.id))
        XCTAssertNil(bag.cost)
        XCTAssertEqual(bag.sell, 0)
        XCTAssertNil(bag.pocket)

        let berry = try XCTUnwrap(items.first)
        let berryDetails = try XCTUnwrap(queries.berryDetails(for: berry.id))
        XCTAssertNil(berryDetails.firmness)
        XCTAssertNil(berryDetails.spicy)
        XCTAssertNil(berryDetails.dry)
        XCTAssertNil(berryDetails.sweet)
        XCTAssertNil(berryDetails.bitter)
        XCTAssertNil(berryDetails.sour)
        XCTAssertEqual(berryDetails.sizeInCm, 0)
    }

    func testCatalogPairOpensOnlyTheExactClosedReadOnlyGeneration() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let legacyURL = root.appendingPathComponent("Pokedex.sqlite")
        let nativeURL = root.appendingPathComponent("PokemonReference.sqlite")
        let generationID = try createLegacyStore(at: legacyURL)

        let writer = try DatabaseQueue(path: nativeURL.path)
        try NativeCatalogSchema.migrator().migrate(writer)
        try writer.write { db in
            try self.insertMetadata(db, generationID: generationID)
            try db.execute(sql: Self.coexistenceFixture)
        }
        try writer.close()

        let legacyBytes = try Data(contentsOf: legacyURL)
        let nativeBytes = try Data(contentsOf: nativeURL)
        let pair: [String: Any] = [
            "format": "PokedexCatalogPair",
            "schemaVersion": 1,
            "generationID": generationID,
            "inputIdentity": Self.identity,
            "artifacts": [
                "legacy": [
                    "fileName": "Pokedex.sqlite", "format": "CoreData",
                    "sha256": Self.sha256(legacyBytes), "bytes": legacyBytes.count,
                    "generationID": generationID,
                ],
                "native": [
                    "fileName": "PokemonReference.sqlite", "format": NativeCatalogSchema.format,
                    "schemaVersion": NativeCatalogSchema.version, "scope": NativeCatalogSchema.scope,
                    "sha256": Self.sha256(nativeBytes), "bytes": nativeBytes.count,
                    "generationID": generationID,
                ],
            ],
        ]
        let pairURL = root.appendingPathComponent("CatalogPair.json")
        let pairData = try JSONSerialization.data(withJSONObject: pair, options: [.sortedKeys])
        try pairData.write(to: pairURL)

        let evidence = root.appendingPathComponent("pair-validation.json")
        try Data("{}".utf8).write(to: evidence)
        let adjacentResource = root.appendingPathComponent("Assets.car")
        try Data("unrelated bundle resource".utf8).write(to: adjacentResource)
        XCTAssertThrowsError(try NativeCatalogReader.openPair(at: root))
        let otherParentLegacyURL = root.appendingPathComponent("nested", isDirectory: true)
            .appendingPathComponent("Pokedex.sqlite", isDirectory: false)
        XCTAssertThrowsError(try NativeCatalogReader.openPair(
            legacyURL: otherParentLegacyURL, nativeURL: nativeURL, descriptorURL: pairURL
        ))

        let bundleReader = try NativeCatalogReader.openPair(
            legacyURL: legacyURL, nativeURL: nativeURL, descriptorURL: pairURL
        )
        XCTAssertEqual(try NativeCatalogQueries(reader: bundleReader).items(for: .sword).map(\.name),
                       ["Oran Berry", "Potion"])
        try bundleReader.close()
        for sqliteURL in [legacyURL, nativeURL] {
            let sidecarURL = URL(fileURLWithPath: sqliteURL.path + "-wal")
            try Data().write(to: sidecarURL)
            XCTAssertThrowsError(try NativeCatalogReader.openPair(
                legacyURL: legacyURL, nativeURL: nativeURL, descriptorURL: pairURL
            ))
            try FileManager.default.removeItem(at: sidecarURL)
        }
        try FileManager.default.removeItem(at: evidence)
        try FileManager.default.removeItem(at: adjacentResource)

        let reader = try NativeCatalogReader.openPair(at: root)
        let queries = NativeCatalogQueries(reader: reader)
        XCTAssertEqual(try queries.items(for: .sword).map(\.name), ["Oran Berry", "Potion"])
        let queue = try XCTUnwrap(reader as? DatabaseQueue)
        XCTAssertThrowsError(try queue.writeWithoutTransaction { db in
            try db.execute(sql: "DELETE FROM catalogMetadata")
        }) { error in
            XCTAssertEqual((error as? DatabaseError)?.resultCode, .SQLITE_READONLY)
        }
        try reader.close()

        var mismatchedPair = pair
        mismatchedPair["generationID"] = "another-generation"
        try JSONSerialization.data(withJSONObject: mismatchedPair, options: [.sortedKeys]).write(to: pairURL)
        XCTAssertThrowsError(try NativeCatalogReader.openPair(at: root))
    }

    func testClosedCatalogRejectsWriteAndPreservesFileDigest() throws {
        try withCatalogURL { url in
            assertReaderRejects(url, reason: "Cannot open")
            XCTAssertFalse(FileManager.default.fileExists(atPath: url.path))
            let writer = try DatabaseQueue(path: url.path)
            try NativeCatalogSchema.migrator().migrate(writer)
            try writer.write(insertMetadata)
            try writer.close()

            let before = try SHA256.hash(data: Data(contentsOf: url))
            let reader = try NativeCatalogReader.open(at: url, expectedInputIdentity: Self.identity)
            // Writing outside a read transaction exercises SQLite's open flags.
            let queue = try XCTUnwrap(reader as? DatabaseQueue)
            XCTAssertThrowsError(try queue.writeWithoutTransaction { db in
                try db.execute(sql: "DELETE FROM catalogMetadata")
            }) { error in
                XCTAssertEqual((error as? DatabaseError)?.resultCode, .SQLITE_READONLY)
            }
            try reader.close()
            XCTAssertEqual(try SHA256.hash(data: Data(contentsOf: url)), before)
            XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: url.deletingLastPathComponent().path),
                           [url.lastPathComponent])
        }
    }

    func testNativeReaderPreservesPOSIXOpenFailuresWithoutExposingPaths() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        let missingDirectory = root.appendingPathComponent("missing", isDirectory: true)
        XCTAssertThrowsError(try NativeCatalogReader.openPair(at: missingDirectory)) { error in
            self.assertPOSIXFailure(error, code: ENOENT, root: root)
        }

        let legacyURL = root.appendingPathComponent("Pokedex.sqlite")
        let nativeURL = root.appendingPathComponent("PokemonReference.sqlite")
        let descriptorURL = root.appendingPathComponent("CatalogPair.json")
        try Data().write(to: descriptorURL)
        try FileManager.default.setAttributes([.posixPermissions: 0], ofItemAtPath: descriptorURL.path)
        defer {
            try? FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: descriptorURL.path)
        }

        XCTAssertThrowsError(try NativeCatalogReader.openPair(
            legacyURL: legacyURL, nativeURL: nativeURL, descriptorURL: descriptorURL
        )) { error in
            self.assertPOSIXFailure(error, code: EACCES, root: root)
        }
    }

    private func assertPOSIXFailure(
        _ error: Error,
        code: Int32,
        root: URL,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        guard let nativeError = error as? NativeCatalogError,
              case let .openFailed(underlying) = nativeError else {
            return XCTFail("Expected a structured POSIX open error, got \(error)", file: file, line: line)
        }
        let posixError = underlying as NSError
        XCTAssertEqual(posixError.domain, NSPOSIXErrorDomain, file: file, line: line)
        XCTAssertEqual(posixError.code, Int(code), file: file, line: line)
        XCTAssertEqual(nativeError.errorDescription, "Cannot open native catalog.", file: file, line: line)
        XCTAssertFalse(nativeError.localizedDescription.contains(root.path), file: file, line: line)
    }

    func testPopulatedV1MustBeRegenerated() throws {
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            let migrator = NativeCatalogSchema.migrator()
            try migrator.migrate(writer, upTo: "native-reference-v1")
            try writer.write { db in
                try db.execute(sql: """
                    INSERT INTO dataset VALUES ('sword',30);
                    INSERT INTO catalogMetadata VALUES ('PokemonReference',1,?,?)
                    """, arguments: ["dataset,pokemon,formsAndStats,pokedexNumbers,abilities", Self.identity])
                assertConstraint(db, sql: "UPDATE catalogMetadata SET version = 2")
            }
            assertReaderRejects(url, reason: "migration history")
            XCTAssertThrowsError(try migrator.migrate(writer)) { error in
                guard case let .validation(message) = error as? NativeCatalogError else {
                    return XCTFail("Expected a native catalog validation error, got \(error)")
                }
                XCTAssertEqual(message, "Regenerate the populated v1 catalog from its reviewed inputs")
            }
            try writer.write { db in
                XCTAssertEqual(try Int.fetchAll(db, sql: "SELECT version FROM catalogMetadata"), [1])
                try db.execute(sql: "DELETE FROM catalogMetadata")
            }
            XCTAssertThrowsError(try migrator.migrate(writer))
            try writer.read { db in
                XCTAssertEqual(try migrator.appliedIdentifiers(db), ["native-reference-v1"])
                XCTAssertEqual(try NativeDataset.fetchAll(db).map(\.game), ["sword"])
                XCTAssertFalse(try db.tableExists("move"))
            }
            try writer.close()
        }
    }

    func testReaderRequiresExactMetadataAndPairedIdentities() throws {
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            try NativeCatalogSchema.migrator().migrate(writer)
            assertReaderRejects(url, reason: "metadata")
            try writer.write(insertMetadata)
            assertReaderRejects(url, expected: String(repeating: "b", count: 64), reason: "input identity")
            assertReaderRejects(url, expected: "", reason: "input identity")
            assertReaderRejects(url, expectedGeneration: String(repeating: "b", count: 64), reason: "generation identity")

            for change in ["format = 'Other'", "version = 2", "scope = 'abilities,pokemon'", "inputIdentity = ''", "generationID = ''"] {
                try writer.write { db in
                    assertConstraint(db, sql: "UPDATE catalogMetadata SET " + change)
                    try db.execute(sql: "PRAGMA ignore_check_constraints = ON")
                    try db.execute(sql: "UPDATE catalogMetadata SET " + change)
                    try db.execute(sql: "PRAGMA ignore_check_constraints = OFF")
                }
                let reason = change.hasPrefix("inputIdentity") ? "input identity" : "metadata"
                assertReaderRejects(url, reason: change.hasPrefix("generationID") ? "metadata" : reason)
                try writer.write { db in
                    try db.execute(sql: "DELETE FROM catalogMetadata")
                    try self.insertMetadata(db)
                }
            }
            try writer.close()
        }
    }

    func testReaderPreservesExpectedAndObservedCatalogIdentities() throws {
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            try NativeCatalogSchema.migrator().migrate(writer)
            try writer.write(insertMetadata)

            let expectedInputIdentity = String(repeating: "b", count: 64)
            XCTAssertThrowsError(try NativeCatalogReader.open(
                at: url,
                expectedInputIdentity: expectedInputIdentity
            )) { error in
                guard let catalogError = error as? NativeCatalogError,
                      case let .inputIdentityMismatch(expected, observed) = catalogError else {
                    return XCTFail("Expected a structured catalog input identity mismatch, got \(error)")
                }
                XCTAssertEqual(expected, expectedInputIdentity)
                XCTAssertEqual(observed, Self.identity)
            }

            let expectedGenerationID = "other-generation"
            XCTAssertThrowsError(try NativeCatalogReader.open(
                at: url,
                expectedInputIdentity: Self.identity,
                expectedGenerationID: expectedGenerationID
            )) { error in
                guard let catalogError = error as? NativeCatalogError,
                      case let .generationIdentityMismatch(expected, observed) = catalogError else {
                    return XCTFail("Expected a structured catalog generation identity mismatch, got \(error)")
                }
                XCTAssertEqual(expected, expectedGenerationID)
                XCTAssertEqual(observed, Self.generationID)
            }
            try writer.close()
        }
    }

    func testReaderPreservesUnderlyingOpenErrorWithoutExposingPath() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        let directory = root.appendingPathComponent("private-location", isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let url = directory.appendingPathComponent("PokemonReference.sqlite")
        let writer = try DatabaseQueue(path: url.path)
        try writer.close()

        XCTAssertThrowsError(try NativeCatalogReader.open(at: url, expectedInputIdentity: Self.identity)) { error in
            guard let catalogError = error as? NativeCatalogError,
                  case let .openFailed(underlying) = catalogError else {
                return XCTFail("Expected the structured database open failure, got \(error)")
            }
            XCTAssertTrue(underlying is DatabaseError)
            XCTAssertEqual(catalogError.localizedDescription, "Cannot open native catalog.")
            XCTAssertFalse(catalogError.localizedDescription.contains(root.path))
        }
    }

    func testBootstrapPreservesUnderlyingNativeCatalogOpenError() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }

        let bundleResolver = PersistenceBootstrap.ResourceResolver.bundle(.pokedexCore)
        let legacySource = try XCTUnwrap(bundleResolver.resourceURL("Pokedex", "sqlite"))
        let descriptorSource = try XCTUnwrap(bundleResolver.resourceURL("CatalogPair", "json"))
        let legacyURL = root.appendingPathComponent("Pokedex.sqlite")
        let nativeURL = root.appendingPathComponent("PokemonReference.sqlite")
        let descriptorURL = root.appendingPathComponent("CatalogPair.json")
        let userDataURL = root.appendingPathComponent("UserData.sqlite")

        try FileManager.default.copyItem(at: legacySource, to: legacyURL)
        let writer = try DatabaseQueue(path: nativeURL.path)
        try writer.write { db in
            try db.execute(sql: "CREATE TABLE unrelated (value TEXT NOT NULL)")
        }
        try writer.close()

        let descriptorData = try Data(contentsOf: descriptorSource)
        var descriptor = try XCTUnwrap(JSONSerialization.jsonObject(with: descriptorData) as? [String: Any])
        var artifacts = try XCTUnwrap(descriptor["artifacts"] as? [String: Any])
        var native = try XCTUnwrap(artifacts["native"] as? [String: Any])
        let nativeData = try Data(contentsOf: nativeURL)
        native["sha256"] = Self.sha256(nativeData)
        native["bytes"] = Int64(nativeData.count)
        artifacts["native"] = native
        descriptor["artifacts"] = artifacts
        try JSONSerialization.data(withJSONObject: descriptor, options: [.sortedKeys]).write(to: descriptorURL)

        let configuration = PersistenceBootstrap.Configuration(
            resolver: .init(
                modelURL: bundleResolver.modelURL,
                resourceURL: { name, extensionName in
                    switch (name, extensionName) {
                    case ("Pokedex", "sqlite"):
                        return legacyURL
                    case ("PokemonReference", "sqlite"):
                        return nativeURL
                    case ("CatalogPair", "json"):
                        return descriptorURL
                    default:
                        return bundleResolver.resourceURL(name, extensionName)
                    }
                }
            ),
            pokedexStore: .bundledCatalog,
            userDataStore: .sqlite(userDataURL),
            validatesBundledCatalog: true
        )

        XCTAssertThrowsError(try PersistenceBootstrap.make(configuration: configuration)) { error in
            guard let bootstrapError = error as? PersistenceBootstrapError,
                  let catalogError = bootstrapError.underlyingError as? NativeCatalogError,
                  case let .openFailed(underlying) = catalogError else {
                return XCTFail("Expected the structured native catalog open error, received \(error)")
            }
            XCTAssertEqual(bootstrapError.stage, .validatingNativeCatalog)
            XCTAssertTrue(underlying is DatabaseError)
            XCTAssertEqual(catalogError.localizedDescription, "Cannot open native catalog.")
            XCTAssertFalse(bootstrapError.localizedDescription.contains(root.path))
        }
        XCTAssertFalse(FileManager.default.fileExists(atPath: userDataURL.path))
    }

    func testReaderRejectsMissingUnknownAndReorderedMigrations() throws {
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            try NativeCatalogSchema.migrator().migrate(writer)
            try writer.write(insertMetadata)
            let v1 = "native-reference-v1"
            let v2 = "native-reference-v2"
            let v3 = "native-reference-v3"
            for history in [[v1], [v2], [v1, v2], [v1, v2, v3, "future"], [v3, v2, v1]] {
                try writer.write { db in
                    try db.execute(sql: "DELETE FROM grdb_migrations")
                    for migration in history {
                        try db.execute(sql: "INSERT INTO grdb_migrations VALUES (?)", arguments: [migration])
                    }
                }
            assertReaderRejects(url, reason: "migration history")
            }
            try writer.close()
        }
    }

    func testEmptyV2CatalogMigratesToTheV3PairSchema() throws {
        let writer = try DatabaseQueue()
        let migrator = NativeCatalogSchema.migrator()
        try migrator.migrate(writer, upTo: NativeCatalogSchema.migrationV2)
        try migrator.migrate(writer)
        try writer.read { db in
            XCTAssertFalse(try migrator.hasSchemaChanges(db))
            XCTAssertEqual(try migrator.appliedIdentifiers(db), [
                NativeCatalogSchema.migrationV1, NativeCatalogSchema.migrationV2, NativeCatalogSchema.migrationV3,
            ])
            let metadata = try Row.fetchAll(db, sql: "PRAGMA table_info(catalogMetadata)")
            XCTAssertTrue(metadata.contains { ($0["name"] as String?) == "generationID" })
            for table in ["location", "locationMap", "locationPokemon", "item", "bagItemInfo", "berryItemInfo"] {
                XCTAssertTrue(try db.tableExists(table), table)
            }
        }
        try writer.close()
    }

    func testCompactSQLFixturesMatchTheSwiftMigrations() throws {
        let repository = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let fixtures = repository.appendingPathComponent("Scripts/tests/fixtures")
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            for version in 1...3 {
                let file = fixtures.appendingPathComponent("pokemon-reference-v\(version).sql")
                let sql = try String(contentsOf: file, encoding: .utf8)
                try writer.write { db in try db.execute(sql: sql) }
                try writer.read { db in
                    XCTAssertFalse(try NativeCatalogSchema.migrator().hasSchemaChanges(db), file.lastPathComponent)
                }
            }
            let migrator = NativeCatalogSchema.migrator()
            try writer.read { db in
                XCTAssertFalse(try migrator.hasSchemaChanges(db), "compact SQL fixtures")
                XCTAssertEqual(try migrator.appliedIdentifiers(db), [
                    NativeCatalogSchema.migrationV1, NativeCatalogSchema.migrationV2, NativeCatalogSchema.migrationV3,
                ])
            }
            try writer.write(insertMetadata)
            try writer.close()
            let reader = try NativeCatalogReader.open(at: url, expectedInputIdentity: Self.identity)
            try reader.close()
        }
    }

    func testReaderRejectsIndexDriftAndMissingMetadataTable() throws {
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            try NativeCatalogSchema.migrator().migrate(writer)
            try writer.write { db in
                try self.insertMetadata(db)
                try db.execute(sql: "DROP INDEX learnsetByForm")
            }
            assertReaderRejects(url, reason: "schema differs")
            try writer.write { try $0.execute(sql: "DROP TABLE catalogMetadata") }
            assertReaderRejects(
                url,
                reason: "Cannot open native catalog.",
                underlyingReason: "catalogMetadata"
            )
            try writer.close()
        }
    }

    func testNationalLearnsetsAndEvolutionMembershipRoundTripThroughReader() throws {
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            try NativeCatalogSchema.migrator().migrate(writer)
            try writer.write { db in
                try self.insertMetadata(db)
                try db.execute(sql: Self.relationshipFixture)
            }
            try writer.close()
            let reader = try NativeCatalogReader.open(at: url, expectedInputIdentity: Self.identity)
            try reader.read { db in
                let move = try XCTUnwrap(NativeMove.where { $0.id.eq(21) }.fetchOne(db))
                XCTAssertEqual(move.dataset, "national")
                XCTAssertNil(move.accuracy)
                XCTAssertEqual(move.power, 0)
                XCTAssertEqual([move.targetSelf, move.targetAlly1, move.targetAlly2,
                                move.targetEnemy1, move.targetEnemy2, move.targetEnemy3],
                               [false, true, false, true, false, true])
                let machine = try XCTUnwrap(NativeMachine.fetchOne(db))
                XCTAssertEqual(machine.dataset, "sword")
                XCTAssertEqual(machine.moveID, 20)
                let entries = try NativeLearnsetEntry.order { $0.id }.fetchAll(db)
                XCTAssertEqual(entries.map(\.method), ["Machine", "Breeding", "Breeding", "Level", "Level", "Tutoring"])
                XCTAssertEqual(entries.first?.moveID, move.id)
                XCTAssertEqual(entries.first?.machineID, machine.id)
                XCTAssertEqual(entries.map(\.level), [0, 0, 0, 1, 2, 0])
                let fathers = try NativeLearnsetFather.fetchAll(db)
                XCTAssertEqual(fathers.map(\.entryID), [32])
                XCTAssertEqual(fathers.map(\.pokemonID), [2])
                let evolutions = try NativeEvolution.order { $0.id }.fetchAll(db)
                XCTAssertEqual(evolutions.count, 2)
                let evolution = try XCTUnwrap(evolutions.first)
                XCTAssertNil(evolution.conditionName)
                XCTAssertNil(evolution.conditionData)
                XCTAssertEqual(evolution.conditionName2, "region")
                XCTAssertEqual(evolution.conditionData2, "hisui")
                XCTAssertEqual(evolution.moveID, move.id)
                XCTAssertEqual(evolution.methodData, "")
                XCTAssertEqual(evolutions.last?.itemDataset, "national")
                XCTAssertEqual(evolutions.last?.itemName, "Leaf Stone")
                let memberships = try NativeFormEvolution.fetchAll(db)
                XCTAssertEqual(memberships.map(\.formID), [11])
                XCTAssertEqual(memberships.map(\.evolutionID), [40])
            }
            try reader.close()
        }
    }

    func testMigrationRejectsInvalidTagsMissingTargetsAndDuplicateMemberships() throws {
        let writer = try DatabaseQueue()
        try NativeCatalogSchema.migrator().migrate(writer)
        try writer.write { db in
            try db.execute(sql: Self.relationshipFixture)
            for sql in [
                "UPDATE move SET dataset = 'sword' WHERE id = 21",
                "UPDATE move SET targetEnemy3 = 2",
                "UPDATE move SET category = 'other'",
                "UPDATE machine SET type = 3",
                "UPDATE machine SET moveID = 21",
                "INSERT INTO machine VALUES (25,'sword',2,7,20)",
                "UPDATE learnsetEntry SET method = 'Other'",
                "UPDATE learnsetEntry SET moveID = 20 WHERE id = 30",
                "UPDATE learnsetEntry SET formID = 999 WHERE id = 30",
                "UPDATE learnsetEntry SET machineID = NULL WHERE id = 30",
                "UPDATE learnsetEntry SET machineID = 999 WHERE id = 30",
                "INSERT INTO learnsetFather VALUES (32,2)",
                "INSERT INTO learnsetFather VALUES (32,999)",
                "UPDATE evolution SET methodName = 'unknown'",
                "UPDATE evolution SET conditionName2 = NULL WHERE id = 40",
                "UPDATE evolution SET moveID = NULL WHERE id = 40",
                "UPDATE evolution SET itemName = NULL WHERE id = 41",
                "UPDATE evolution SET toFormID = 999 WHERE id = 40",
                "INSERT INTO formEvolution VALUES (11,40)",
                "INSERT INTO formEvolution VALUES (11,999)",
            ] {
                self.assertConstraint(db, sql: sql)
            }
        }
    }

    private static let identity = String(repeating: "a", count: 64)
    private static let generationID = "legacy-store-generation"
    private static let scope = NativeCatalogSchema.scope

    private func withCatalogURL(_ body: (URL) throws -> Void) throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        try body(root.appendingPathComponent("PokemonReference.sqlite"))
    }

    private func insertMetadata(_ db: Database) throws {
        try insertMetadata(db, generationID: Self.generationID)
    }

    private func insertMetadata(_ db: Database, generationID: String) throws {
        try db.execute(sql: "INSERT INTO catalogMetadata VALUES ('PokemonReference',3,?,?,?)",
                       arguments: [Self.scope, Self.identity, generationID])
    }

    private func createLegacyStore(at url: URL) throws -> String {
        let coordinator = NSPersistentStoreCoordinator(managedObjectModel: NSManagedObjectModel())
        let store = try coordinator.addPersistentStore(
            ofType: NSSQLiteStoreType, configurationName: nil, at: url,
            options: [NSSQLitePragmasOption: ["journal_mode": "DELETE"]]
        )
        let generationID = try XCTUnwrap(coordinator.metadata(for: store)[NSStoreUUIDKey] as? String)
        try coordinator.remove(store)
        return generationID
    }

    private static func sha256(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    private func assertReaderRejects(
        _ url: URL,
        expected: String = identity,
        expectedGeneration: String? = nil,
        reason: String,
        underlyingReason: String? = nil,
        file: StaticString = #filePath,
        line: UInt = #line
    ) {
        XCTAssertThrowsError(try NativeCatalogReader.open(
            at: url, expectedInputIdentity: expected, expectedGenerationID: expectedGeneration
        ), file: file, line: line) { error in
            guard let catalogError = error as? NativeCatalogError else {
                return XCTFail("Expected a pipeline validation error, got \(error)", file: file, line: line)
            }
            let publicMessage = catalogError.errorDescription ?? ""
            XCTAssertTrue(publicMessage.contains(reason), publicMessage, file: file, line: line)
            XCTAssertFalse(publicMessage.contains(url.path), publicMessage, file: file, line: line)
            if let underlyingReason {
                guard let databaseError = catalogError.underlyingError as? DatabaseError else {
                    return XCTFail("Expected an underlying SQLite error, got \(catalogError)", file: file, line: line)
                }
                XCTAssertEqual(databaseError.resultCode, .SQLITE_ERROR, file: file, line: line)
                XCTAssertTrue(
                    databaseError.message?.contains(underlyingReason) == true,
                    databaseError.message ?? "SQLite error has no message",
                    file: file,
                    line: line
                )
            }
        }
    }

    private func assertConstraint(_ db: Database, sql: String, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertThrowsError(try db.execute(sql: sql), sql, file: file, line: line) { error in
            XCTAssertEqual((error as? DatabaseError)?.resultCode, .SQLITE_CONSTRAINT, sql, file: file, line: line)
        }
    }

    private static let coexistenceFixture = """
        INSERT INTO dataset VALUES ('sword',30);
        INSERT INTO pokemon VALUES
            (1,'sword',25,'Pikachu','pikachu',1,'Electric',NULL,45,'Medium Fast',NULL,'[]','url','url',1,'25'),
            (2,'sword',1,'Bulbasaur','bulbasaur',1,'Grass',NULL,45,'Medium Slow',NULL,'[]','url','url',1,'1');
        INSERT INTO location VALUES
            (1,'sword','Kanto','Zeta Road','zeta road',1,NULL,'db'),
            (2,'sword','Kanto','Alpha Cave','alpha cave',2,'bulb',NULL);
        INSERT INTO locationMap VALUES
            (1,1,'sword','Forest','forest-map'),
            (2,1,'sword','Cave','cave-map');
        INSERT INTO locationPokemon VALUES
            (1,'sword',1,2,NULL,'Tall Grass','Walking','none','50','percent',5,NULL,NULL),
            (2,'sword',1,1,'at night','Tall Grass','Walking','night','25','percent',10,20,'night'),
            (3,'sword',1,2,'in cave','Cave','Walking','none','30','percent',3,8,NULL),
            (4,'sword',2,2,NULL,'Cave','Fishing','none','10','percent',1,NULL,NULL);
        INSERT INTO item VALUES
            (10,'sword',2,'Potion','potion',1,'Potion',0,'Restores HP','bulb','db'),
            (11,'sword',1,'Oran Berry','oran berry',3,'Oran-Berry',1,'A berry','bulb','db');
        INSERT INTO bagItemInfo VALUES (10,'Restores HP',NULL,0,NULL);
        INSERT INTO berryItemInfo VALUES (11,'A berry',NULL,NULL,NULL,NULL,NULL,NULL,0.0);
        """

    private static let relationshipFixture = """
        INSERT INTO dataset VALUES ('sword',30), ('national',0);
        INSERT INTO pokemon VALUES
            (2,'national',387,'Turtwig','turtwig',4,'Grass',NULL,45,'Medium',NULL,'[]','url','url',1,'387'),
            (3,'national',388,'Grotle','grotle',4,'Grass',NULL,45,'Medium',NULL,'[]','url','url',1,'388');
        INSERT INTO pokemonForm VALUES
            (11,2,0,'Turtwig','Turtwig','Leaf','Entry','Grass',NULL,1,1,'Green',1,1),
            (12,3,0,'Grotle','Turtwig','Grove','Entry','Grass',NULL,1,1,'Green',1,1);
        INSERT INTO item VALUES (90,'national',0,'Leaf Stone','leaf stone',1,'Leaf-Stone',0,'','url','url');
        INSERT INTO move VALUES
            (20,'sword',414,'Earth Power','earth power','Ground','special',4,100,90,10,16,0,'Move','Target',0,0,0,1,0,0,'url','url'),
            (21,'national',414,'Earth Power','earth power','Ground','special',4,NULL,0,NULL,NULL,0,'Move','Target',0,1,0,1,0,1,'url','url');
        INSERT INTO machine VALUES (23,'sword',2,7,20);
        INSERT INTO learnsetEntry VALUES
            (30,'national','Machine',0,11,21,23), (31,'national','Breeding',0,11,21,NULL),
            (32,'national','Breeding',0,11,21,NULL), (33,'national','Level',1,11,21,NULL),
            (34,'national','Level',2,11,21,NULL), (35,'national','Tutoring',0,11,21,NULL);
        INSERT INTO learnsetFather VALUES (32,2);
        INSERT INTO evolution VALUES
            (40,'national','Turtwig',11,12,'levelUpKnowingMove','',NULL,NULL,'region','hisui',21,NULL,NULL,NULL,NULL),
            (41,'national','Turtwig',11,12,'useItem','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,'national','Leaf Stone');
        INSERT INTO formEvolution VALUES (11,40);
        """
}
