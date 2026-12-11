@testable import DatabasePipelineSupport
import PokedexCore
import Foundation
import XCTest

final class CatalogMoveInputTests: XCTestCase {
    func testMoveDescriptionsStartAtIntroductionAndFollowGameOrder() {
        let descriptions = CatalogMoveInputs.descriptions(
            ["red": "Early", "shield": "Shield", "scarlet": "Scarlet", "violet": "Violet"],
            introduced: .viii
        )
        XCTAssertNil(descriptions[.red])
        XCTAssertNil(descriptions[.sword])
        XCTAssertEqual(descriptions[.brilliantDiamond], "Shield")
        XCTAssertEqual(descriptions[.violet], "Violet")
        XCTAssertEqual(descriptions[.national], "Scarlet")
        let firstGeneration = CatalogMoveInputs.descriptions([:], introduced: .i)
        XCTAssertEqual(firstGeneration[.red], "This move has no description in \(Game.red.title).")
    }

    /// The aliases used by older games may resolve a reference. Two competing
    /// definitions for the same alias must fail before the machine tables are read.
    func testCompetingMoveDefinitionsFailWithTheirLookupName() throws {
        let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at: root) }
        let input = root.appendingPathComponent("inputs")
        let data = input.appendingPathComponent("Crawlers/Data")
        let research = input.appendingPathComponent("Research")
        try FileManager.default.createDirectory(at: data, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: research, withIntermediateDirectories: true)
        let fields = ["number": "42", "generationIntroduced": "Generation II", "type": "Dark",
                      "gold": "A test description", "targetSelf": "0", "targetAlly1": "0",
                      "targetAlly2": "0", "targetFoe1": "1", "targetFoe2": "0", "targetFoe3": "0",
                      "targetDescription": "One opponent"]
        try JSONEncoder().encode(["Faint Attack": fields, "Feint Attack": fields])
            .write(to: data.appendingPathComponent("Moves.json"))
        let links = "name\tbulbapediaURL\tpokemonDBURL\nFeint Attack\thttps://example.com/move\thttps://example.com/move\n"
        try Data(links.utf8).write(to: research.appendingPathComponent("MoveExternalLinks.tsv"))
        let options = try DatabaseLoaderOptions(repositoryRoot: root, inputRoot: input,
                                                outputDatabase: root.appendingPathComponent("candidate/Pokedex.sqlite"))
        XCTAssertThrowsError(try CatalogMoveInputs(loader: Helper(options: options))) { error in
            guard case PipelineError.generation(let detail) = error else {
                return XCTFail("Expected a generation error, received \(error)")
            }
            XCTAssertTrue(detail.contains("Ambiguous move name: Feint Attack"))
        }
    }
}
