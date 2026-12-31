import XCTest

@testable import PokedexCore

final class GameBitwiseValueTests: XCTestCase {
  func testReleasedGamesRetainTheirPersistedValues() {
    let expectedValues: [(Game, Int64)] = [
      (.red, 0x00_0000_0001), (.blue, 0x00_0000_0002), (.yellow, 0x00_0000_0004), (.gold, 0x00_0000_0008),
      (.silver, 0x00_0000_0010), (.crystal, 0x00_0000_0020), (.ruby, 0x00_0000_0040), (.sapphire, 0x00_0000_0080),
      (.emerald, 0x00_0000_0100), (.fireRed, 0x00_0000_0200), (.leafGreen, 0x00_0000_0400), (.diamond, 0x00_0000_0800),
      (.pearl, 0x00_0000_1000), (.platinum, 0x00_0000_2000), (.heartGold, 0x00_0000_4000),
      (.soulSilver, 0x00_0000_8000), (.black, 0x00_0001_0000), (.white, 0x00_0002_0000), (.black2, 0x00_0004_0000),
      (.white2, 0x00_0008_0000), (.x, 0x00_0010_0000), (.y, 0x00_0020_0000), (.omegaRuby, 0x00_0040_0000),
      (.alphaSapphire, 0x00_0080_0000), (.sun, 0x00_0100_0000), (.moon, 0x00_0200_0000), (.ultraSun, 0x00_0400_0000),
      (.ultraMoon, 0x00_0800_0000), (.letsGoPikachu, 0x00_1000_0000), (.letsGoEevee, 0x00_2000_0000),
      (.sword, 0x00_4000_0000), (.shield, 0x00_8000_0000), (.brilliantDiamond, 0x01_0000_0000),
      (.shiningPearl, 0x02_0000_0000), (.legendsArceus, 0x04_0000_0000), (.scarlet, 0x08_0000_0000),
      (.violet, 0x10_0000_0000),
    ]

    XCTAssertEqual(expectedValues.map(\.0), Game.releasedGames.sorted())
    for (game, expectedValue) in expectedValues {
      XCTAssertEqual(game.bitwiseValue, expectedValue, "Unexpected persisted value for \(game)")
    }
  }

  func testReleasedGameValuesAreUniqueSingleBits() {
    let values = Game.releasedGames.map(\.bitwiseValue)

    XCTAssertEqual(Set(values).count, values.count)
    XCTAssertTrue(values.allSatisfy { value in value > 0 && value & (value - 1) == 0 })
  }

  func testNationalHasNoPersistedPurchaseBit() { XCTAssertEqual(Game.national.bitwiseValue, 0) }
}
