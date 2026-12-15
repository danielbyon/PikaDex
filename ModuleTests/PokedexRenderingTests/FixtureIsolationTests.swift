import PokedexCore
import PokedexPreviewSupport
import XCTest

final class FixtureIsolationTests: XCTestCase {
    @MainActor func testPreviewStoresAreIndependent() async throws {
        let empty = try PreviewFixtures(populated: false).stores
        let populated = try PreviewFixtures(populated: true).stores
        XCTAssertFalse(empty.nativeCatalog === populated.nativeCatalog)
        XCTAssertFalse(empty.pokedex === populated.pokedex)
        XCTAssertFalse(empty.userData === populated.userData)
        let catalog = PokemonReferenceQueries(reader: populated.nativeCatalog)
        let water = try await catalog.matchingForms(game: .sword, primary: .water, secondary: .ground)
        XCTAssertEqual(water.map(\.formName), ["West Sea Form", "East Sea Form"])
        let untouched = try await PokemonReferenceQueries(reader: empty.nativeCatalog)
            .matchingForms(game: .sword, primary: .water, secondary: .ground)
        XCTAssertTrue(untouched.isEmpty)
        let fire = try await catalog.matchingForms(game: .sword, primary: .fire, secondary: .flying)
        XCTAssertEqual(fire.map(\.pokemonName), ["Charizard"])
        XCTAssertTrue(try empty.pokedex.fetch(PokemonDetailForm.self, filter: .init(game: .sword)).isEmpty)
    }
}
