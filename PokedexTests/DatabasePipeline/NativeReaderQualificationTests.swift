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
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: root, withIntermediateDirectories: true)
        defer { try? FileManager.default.removeItem(at: root) }
        let url = root.appendingPathComponent("PokemonReference.sqlite")
        XCTAssertThrowsError(try NativeCatalogReader.open(at: url))
        XCTAssertFalse(FileManager.default.fileExists(atPath: url.path))
        let writer = try DatabaseQueue(path: url.path)
        try NativeCatalogSchema.migrator().migrate(writer)
        XCTAssertThrowsError(try NativeCatalogReader.open(at: url))
        try writer.write { db in
            try db.execute(sql: "INSERT INTO catalogMetadata VALUES (?,1,?,?)",
                           arguments: [NativeCatalogSchema.format, NativeCatalogSchema.scope, "fixture"])
        }
        try writer.close()
        let before = try SHA256.hash(data: Data(contentsOf: url))
        let reader = try NativeCatalogReader.open(at: url)
        // Use the underlying connection outside GRDB's read transaction to test the open flags.
        let reopenedQueue = try XCTUnwrap(reader as? DatabaseQueue)
        XCTAssertThrowsError(try reopenedQueue.writeWithoutTransaction { db in
            try db.execute(sql: "DELETE FROM catalogMetadata")
        }) { error in
            XCTAssertEqual((error as? DatabaseError)?.resultCode, .SQLITE_READONLY)
        }
        try reopenedQueue.close()
        XCTAssertEqual(try SHA256.hash(data: Data(contentsOf: url)), before)
    }
}
