import Foundation
import PokedexCore
import SQLiteData
import XCTest

final class MoveReferenceQueryTests: XCTestCase {
    private typealias Queries = MoveReferenceQueries
    private let national = Queries.FormKey(game: "national", speciesIndex: 25, ordinal: 0, formName: "Pikachu")
    private let sword = Queries.FormKey(game: "sword", speciesIndex: 25, ordinal: 0, formName: "Pikachu")
    private let ice = Queries.MoveKey(game: "national", moveIndex: 406, name: "Ice Beam")

    private func fixture(foreignKeysEnabled: Bool = true) throws -> DatabaseQueue {
        var configuration = Configuration()
        configuration.foreignKeysEnabled = foreignKeysEnabled
        let queue = try DatabaseQueue(configuration: configuration)
        try NativeCatalogSchema.migrator().migrate(queue)
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO dataset VALUES ('national', 99), ('sword', 30);
                INSERT INTO pokemon VALUES
                  (7,'sword',25,'Pikachu','pikachu',1,'Electric',NULL,1,'Medium',NULL,'[]','url','url',1,'sprite'),
                  (3,'national',25,'Pikachu','pikachu',1,'Electric',NULL,1,'Medium',NULL,'[]','url','url',2,'sprite'),
                  (1,'national',26,'Raichu','raichu',1,'Electric',NULL,1,'Medium',NULL,'[]','url','url',1,'sprite');
                INSERT INTO pokemonForm VALUES
                  (4,3,1,'Partner Pikachu','Pikachu','Mouse','Entry','Electric',NULL,1,1,'Yellow',1,1),
                  (9,7,0,'Pikachu','Pikachu','Mouse','Entry','Electric',NULL,1,1,'Yellow',1,1),
                  (8,3,0,'Pikachu','Pikachu','Mouse','Entry','Electric',NULL,1,1,'Yellow',1,1),
                  (2,1,0,'Raichu','Pikachu','Mouse','Entry','Electric',NULL,1,1,'Yellow',1,1);
                INSERT INTO move VALUES
                  (8,'sword',406,'Ice Beam','ice beam','Ice','special',1,100,90,10,16,0,'sword','target',0,0,0,1,0,0,'url','url'),
                  (3,'national',406,'Ice Beam','ice beam','Ice','special',1,NULL,0,10,16,0,'national','target',0,0,0,1,0,0,'url','url'),
                  (2,'national',920,'Wish','wish','Normal','status',3,0,0,10,16,0,'wish','target',1,0,0,0,0,0,'url','url');
                INSERT INTO machine VALUES
                  (6,'sword',2,5,8), (4,'national',2,5,3), (7,'national',0,12,3);
                """)
        }
        return queue
    }

    private func assertValidation<T>(_ operation: @autoclosure () throws -> T, contains text: String,
                                     file: StaticString = #filePath, line: UInt = #line) {
        XCTAssertThrowsError(try operation(), file: file, line: line) { error in
            guard case let .validation(message) = error as? NativeCatalogError else {
                return XCTFail("Expected a catalog validation error, got \(error)", file: file, line: line)
            }
            XCTAssertTrue(message.contains(text), message, file: file, line: line)
        }
    }

    func testMoveDetailAndMachinesUseExactDatasetIndexAndName() throws {
        let queries = try Queries(reader: fixture())
        let detail = try XCTUnwrap(queries.detail(ice))
        XCTAssertEqual(detail.power, 0)
        XCTAssertNil(detail.accuracy)
        XCTAssertEqual(detail.moveDescription, "national")
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(detail)) as? [String: Any])
        XCTAssertTrue(json["accuracy"] is NSNull)
        XCTAssertEqual(json["power"] as? Int, 0)

        let wrongIndex = Queries.MoveKey(game: "national", moveIndex: 920, name: "Ice Beam")
        let wrongName = Queries.MoveKey(game: "national", moveIndex: 406, name: "Wish")
        for key in [wrongIndex, wrongName] {
            XCTAssertNil(try queries.detail(key))
            XCTAssertEqual(try queries.machines(for: key), [])
            XCTAssertEqual(try queries.learners(of: key, method: .machine), [])
        }
        let machines = try queries.machines(for: ice)
        XCTAssertEqual(machines.map(\.kind), ["TM", "TR"])
        XCTAssertEqual(machines.map(\.number), [12, 5])
        XCTAssertEqual(machines.map(\.move), [ice, ice])
    }

    func testReverseMachineFiltersLinkedMoveIndexAndBothLearnsetDatasets() throws {
        let queue = try fixture()
        try queue.write { db in
            // The two valid National entries deliberately disagree about the entry and machine moves.
            try db.execute(sql: """
                INSERT INTO machine VALUES (1,'national',0,1,2);
                INSERT INTO learnsetEntry VALUES
                  (1,'national','Machine',0,8,3,1),
                  (2,'national','Machine',0,4,3,4),
                  (3,'sword','Machine',0,9,8,6),
                  (4,'national','Machine',0,9,3,6),
                  (5,'national','Machine',0,8,2,6);
                """)
        }
        let queries = Queries(reader: queue)
        let rows = try queries.learners(of: ice, method: .machine)
        XCTAssertEqual(rows.map(\.form.formName), ["Pikachu", "Partner Pikachu"])
        XCTAssertEqual(rows.map(\.move.name), ["Wish", "Ice Beam"])
        XCTAssertEqual(rows.map(\.machine?.game), ["sword", "national"])
        XCTAssertEqual(rows.map(\.machine?.move.moveIndex), [406, 406])
        let forward = try queries.learnset(for: national, method: .machine, named: "Wish")
        XCTAssertEqual(forward, Array(rows.prefix(1)))
        // A released-game entry can never borrow a machine from another game.
        try queue.write { try $0.execute(sql: "UPDATE learnsetEntry SET machineID=4 WHERE id=3") }
        assertValidation(try queries.learners(of: .init(game: "sword", moveIndex: 406, name: "Ice Beam"), method: .machine),
                         contains: "wrong-game machine")
    }

    func testForwardLearnsetsSortByLevelThenMoveAndPreserveInclusiveBoundary() throws {
        let queue = try fixture()
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO learnsetEntry VALUES
                  (2,'national','Level',11,8,3,NULL), (1,'national','Level',11,8,2,NULL),
                  (5,'national','Level',12,8,3,NULL), (6,'national','Level',1,8,2,NULL),
                  (3,'national','Level',1,4,3,NULL), (4,'sword','Level',1,9,8,NULL),
                  (7,'national','Tutoring',0,8,2,NULL), (8,'national','Tutoring',0,8,3,NULL);
                """)
        }
        let queries = Queries(reader: queue)
        let rows = try queries.learnset(for: national, method: .level, maxLevel: 11)
        XCTAssertEqual(rows.map(\.level), [1, 11, 11])
        XCTAssertEqual(rows.map(\.move.name), ["Wish", "Ice Beam", "Wish"])
        XCTAssertEqual(try queries.learnset(for: national, method: .level, maxLevel: 0), [])
        XCTAssertEqual(try queries.learnset(for: national, method: .tutoring).map(\.move.name), ["Ice Beam", "Wish"])
        let learners = try queries.learners(of: ice, method: .level)
        XCTAssertEqual(learners.map(\.form.ordinal), [0, 0, 1])
        XCTAssertEqual(learners.map(\.level), [11, 12, 1])
        assertValidation(try queries.learnset(for: .init(game: "national", speciesIndex: 26, ordinal: 0, formName: "Pikachu"),
                                              method: .level), contains: "Missing catalog form")
    }

    func testFathersDistinguishAbsentEntryEmptyListAmbiguousMoveAndWrongGame() throws {
        let queue = try fixture()
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO learnsetEntry VALUES (1,'national','Breeding',0,8,2,NULL);
                """)
        }
        let queries = Queries(reader: queue)
        func entries(_ name: String) throws -> [Queries.Entry] {
            try queries.learnset(for: national, method: .breeding, named: name, includingFathers: true)
        }
        XCTAssertEqual(try entries("Recover"), [])
        XCTAssertEqual(try XCTUnwrap(entries("WISH").first).fathers, [])
        try queue.write { try $0.execute(sql: "INSERT INTO learnsetFather VALUES (1,1), (1,3)") }
        XCTAssertEqual(try entries("Wish").first?.fathers?.map(\.name), ["Pikachu", "Raichu"])
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO learnsetEntry VALUES (2,'national','Breeding',0,8,3,NULL);
                INSERT INTO learnsetFather VALUES (2,1);
                """)
        }
        let all = try queries.learnset(for: national, method: .breeding, includingFathers: true)
        XCTAssertEqual(all.map(\.move.name), ["Ice Beam", "Wish"])
        XCTAssertEqual(all.map { $0.fathers?.map(\.name) }, [["Raichu"], ["Pikachu", "Raichu"]])
        try queue.write { try $0.execute(sql: "INSERT INTO learnsetFather VALUES (1,7)") }
        assertValidation(try entries("Wish"), contains: "wrong-game father")
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO move VALUES
                  (6,'national',921,'WISH','wish','Normal','status',3,0,0,10,16,0,'other','target',1,0,0,0,0,0,'url','url');
                """)
        }
        assertValidation(try entries("Wish"), contains: "Ambiguous move name")
    }

    func testDanglingRelationshipsThrowInsteadOfAppearingAsEmptyLists() throws {
        // A damaged catalog can contain links the writer's foreign keys would reject.
        let queue = try fixture(foreignKeysEnabled: false)
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO learnsetEntry VALUES (1,'national','Machine',0,8,3,404);
                INSERT INTO evolution VALUES
                  (1,'national','Pikachu',8,2,'levelUpKnowingMove','',NULL,NULL,NULL,NULL,404,NULL,NULL,NULL,NULL);
                INSERT INTO formEvolution VALUES (8,1);
                """)
        }
        let queries = Queries(reader: queue)
        assertValidation(try queries.learnset(for: national, method: .machine), contains: "Missing or wrong-game machine")
        assertValidation(try queries.family(of: national), contains: "Missing or wrong-game move")
    }

    func testEvolutionReadsMembershipSecondConditionAndDeferredItemIdentity() throws {
        let queue = try fixture(foreignKeysEnabled: false)
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO evolution VALUES
                  (1,'national','Pikachu',8,2,'useItem','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,'national','Thunder Stone'),
                  (3,'national','Pikachu',8,2,'levelUp','20',NULL,NULL,'region','hisui',NULL,NULL,NULL,NULL,NULL),
                  (5,'national','Pikachu',4,2,'levelUpKnowingMove','',NULL,NULL,NULL,NULL,2,NULL,NULL,NULL,NULL),
                  (7,'national','Pikachu',8,2,'trade','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
                INSERT INTO formEvolution VALUES (8,5), (8,1), (8,3);
                """)
        }
        let queries = Queries(reader: queue)
        let rows = try queries.family(of: national)
        XCTAssertEqual(rows.map(\.method.name), ["levelUp", "useItem", "levelUpKnowingMove"])
        XCTAssertNil(rows[0].condition)
        XCTAssertEqual(rows[0].condition2?.name, "region")
        XCTAssertEqual(rows[0].condition2?.data, "hisui")
        XCTAssertEqual(rows[1].item?.game, "national")
        XCTAssertEqual(rows[1].item?.name, "Thunder Stone")
        XCTAssertEqual(rows[2].move?.name, "Wish")
        XCTAssertEqual(try queries.family(of: sword), [])
        let json = try XCTUnwrap(JSONSerialization.jsonObject(with: JSONEncoder().encode(rows[0])) as? [String: Any])
        XCTAssertTrue(json["condition"] is NSNull)
        XCTAssertNil(json["item"])
        try queue.write { try $0.execute(sql: "DELETE FROM formEvolution WHERE evolutionID=1") }
        XCTAssertEqual(try queries.family(of: national).map(\.method.name), ["levelUp", "levelUpKnowingMove"])
        try queue.write { try $0.execute(sql: "UPDATE evolution SET conditionData2='Atlantis' WHERE id=3") }
        assertValidation(try queries.family(of: national), contains: "Invalid condition")
    }

    func testEvolutionRejectsWrongGameRequiredTargetsAndInvalidLevelPayload() throws {
        let queue = try fixture(foreignKeysEnabled: false)
        try queue.write { db in
            try db.execute(sql: """
                INSERT INTO evolution VALUES
                  (1,'national','Pikachu',8,2,'levelUpWithPartyMember','',NULL,NULL,NULL,NULL,NULL,7,NULL,NULL,NULL);
                INSERT INTO formEvolution VALUES (8,1);
                """)
        }
        let queries = Queries(reader: queue)
        assertValidation(try queries.family(of: national), contains: "wrong-game species")
        try queue.write { try $0.execute(sql: "UPDATE evolution SET methodName='levelUp',methodData='later',pokemonID=NULL") }
        assertValidation(try queries.family(of: national), contains: "Invalid evolution level")
        try queue.write { try $0.execute(sql: "UPDATE evolution SET methodData='12',toFormID=9") }
        assertValidation(try queries.family(of: national), contains: "wrong-game evolution endpoint")
        try queue.write { db in
            try db.execute(sql: """
                UPDATE evolution SET toFormID=2,methodName='useItem',methodData='',itemDataset='sword',itemName='Thunder Stone';
                """)
        }
        assertValidation(try queries.family(of: national), contains: "wrong-game item key")
    }
}
