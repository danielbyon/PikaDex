import CryptoKit
import DatabasePipelineSupport
import Foundation
import SQLiteData
import XCTest

final class NativeReaderQualificationTests: XCTestCase {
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
            assertReaderRejects(url, reason: "migrations")
            XCTAssertThrowsError(try migrator.migrate(writer)) { error in
                XCTAssertEqual(error as? PipelineError, .validation("Regenerate the populated v1 catalog from its reviewed inputs"))
            }
            try writer.write { db in
                XCTAssertEqual(try NativeCatalogMetadata.fetchAll(db).map(\.version), [1])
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

    func testReaderRequiresExactMetadataAndReviewedInputIdentity() throws {
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            try NativeCatalogSchema.migrator().migrate(writer)
            assertReaderRejects(url, reason: "metadata")
            try writer.write(insertMetadata)
            assertReaderRejects(url, expected: String(repeating: "b", count: 64), reason: "input identity")
            assertReaderRejects(url, expected: "", reason: "input identity")

            for change in ["format = 'Other'", "version = 1", "scope = 'abilities,pokemon'", "inputIdentity = ''"] {
                try writer.write { db in
                    assertConstraint(db, sql: "UPDATE catalogMetadata SET " + change)
                    try db.execute(sql: "PRAGMA ignore_check_constraints = ON")
                    try db.execute(sql: "UPDATE catalogMetadata SET " + change)
                    try db.execute(sql: "PRAGMA ignore_check_constraints = OFF")
                }
                assertReaderRejects(url, reason: change.hasPrefix("inputIdentity") ? "input identity" : "metadata")
                try writer.write { db in
                    try db.execute(sql: "DELETE FROM catalogMetadata")
                    try self.insertMetadata(db)
                }
            }
            try writer.close()
        }
    }

    func testReaderRejectsMissingUnknownAndReorderedMigrations() throws {
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            try NativeCatalogSchema.migrator().migrate(writer)
            try writer.write(insertMetadata)
            let v1 = "native-reference-v1"
            let v2 = "native-reference-v2"
            for history in [[v1], [v2], [v1, v2, "future"], [v2, v1]] {
                try writer.write { db in
                    try db.execute(sql: "DELETE FROM grdb_migrations")
                    for migration in history {
                        try db.execute(sql: "INSERT INTO grdb_migrations VALUES (?)", arguments: [migration])
                    }
                }
                assertReaderRejects(url, reason: "migrations")
            }
            try writer.close()
        }
    }

    func testCompactSQLFixturesMatchTheSwiftMigrations() throws {
        let repository = URL(fileURLWithPath: #filePath)
            .deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let fixtures = repository.appendingPathComponent("Scripts/tests/fixtures")
        try withCatalogURL { url in
            let writer = try DatabaseQueue(path: url.path)
            for version in 1...2 {
                let file = fixtures.appendingPathComponent("pokemon-reference-v\(version).sql")
                let sql = try String(contentsOf: file, encoding: .utf8)
                try writer.write { db in try db.execute(sql: sql) }
                try writer.read { db in
                    XCTAssertFalse(try NativeCatalogSchema.migrator().hasSchemaChanges(db), file.lastPathComponent)
                }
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
            assertReaderRejects(url, reason: "catalogMetadata")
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
    private static let scope = "dataset,pokemon,formsAndStats,pokedexNumbers,abilities,moves,machines,learnsets,evolutions"

    private func withCatalogURL(_ body: (URL) throws -> Void) throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        try body(root.appendingPathComponent("PokemonReference.sqlite"))
    }

    private func insertMetadata(_ db: Database) throws {
        try db.execute(sql: "INSERT INTO catalogMetadata VALUES ('PokemonReference',2,?,?)",
                       arguments: [Self.scope, Self.identity])
    }

    private func assertReaderRejects(_ url: URL, expected: String = identity, reason: String,
                                     file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertThrowsError(try NativeCatalogReader.open(at: url, expectedInputIdentity: expected), file: file, line: line) { error in
            guard case let .validation(message) = error as? PipelineError else {
                return XCTFail("Expected a pipeline validation error, got \(error)", file: file, line: line)
            }
            XCTAssertTrue(message.contains(reason), message, file: file, line: line)
            XCTAssertTrue(message.contains(url.path), message, file: file, line: line)
        }
    }

    private func assertConstraint(_ db: Database, sql: String, file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertThrowsError(try db.execute(sql: sql), sql, file: file, line: line) { error in
            XCTAssertEqual((error as? DatabaseError)?.resultCode, .SQLITE_CONSTRAINT, sql, file: file, line: line)
        }
    }

    private static let relationshipFixture = """
        INSERT INTO dataset VALUES ('sword',30), ('national',0);
        INSERT INTO pokemon VALUES
            (2,'national',387,'Turtwig','turtwig',4,'Grass',NULL,45,'Medium',NULL,'[]','url','url',1,'387'),
            (3,'national',388,'Grotle','grotle',4,'Grass',NULL,45,'Medium',NULL,'[]','url','url',1,'388');
        INSERT INTO pokemonForm VALUES
            (11,2,0,'Turtwig','Turtwig','Leaf','Entry','Grass',NULL,1,1,'Green',1,1),
            (12,3,0,'Grotle','Turtwig','Grove','Entry','Grass',NULL,1,1,'Green',1,1);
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
