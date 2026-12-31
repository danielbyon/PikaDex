import Foundation
import PokedexCore
import XCTest

@testable import DatabasePipelineSupport

final class CatalogLearnsetTests: XCTestCase {
  func testInheritanceAndNationalCopiesPreserveMethodAndRelationshipDestinations() throws {
    try withInputs { inputs in
      try inputs.write(
        "LearnsetLevel3",
        """
        {"Mr. Mime":{"gen8":{"sword.Mr. Mime":[{"name":"Ice Beam","level":"7*"}],
                             "sword.Galarian Mr. Mime":[{"name":"Wish","level":"?"}]}}}
        """,
      )
      try inputs.write("LearnsetMachines3", #"{"Mr. Mime":{"gen8":{"sword.Mr. Mime":["TR05"]}}}"#)
      try inputs.write("LearnsetTutoring3", #"{"Mr. Mime":{"gen8":{"sword.both":["Ice Beam"]}}}"#)
      try inputs.write(
        "LearnsetBreeding",
        """
        {"Mr. Mime":{"sword":{"Wish":["NidoranM","Nidoran♂","Missingno."],"Ice Beam":["866"]}}}
        """,
      )
      var rows: [NativeLearnsetEntry] = []
      var fathers: [Int: [Int]] = [:]
      try inputs.generator()
        .generate { entry, ids in
          rows.append(entry)
          fathers[entry.id] = ids
        }
      // Scarlet has the newest base form and an empty learnset. The regional form last appeared in Sword.
      XCTAssertFalse(rows.contains { $0.formID == 500 })
      let swordBase = rows.filter { $0.formID == 100 }
      XCTAssertEqual(swordBase.filter { $0.method == "Level" }.map(\.level), [7])
      let sword = rows.filter { $0.formID == 101 }
      let national = rows.filter { $0.formID == 501 }
      XCTAssertEqual(sword.filter { $0.method == "Level" }.map(\.moveID), [10])
      XCTAssertEqual(national.filter { $0.method == "Level" }.map(\.level), [1])
      XCTAssertEqual(national.filter { $0.method == "Level" }.map(\.moveID), [30])
      XCTAssertEqual(national.filter { $0.method == "Tutoring" }.map(\.moveID), [31])
      XCTAssertEqual(national.filter { $0.method == "Machine" }.compactMap(\.machineID), [79])
      XCTAssertEqual(national.filter { $0.method == "Machine" }.map(\.moveID), [31])
      XCTAssertFalse(sword.contains { $0.method == "Breeding" && $0.moveID == 11 })
      let sourceWish = try XCTUnwrap(sword.first { $0.method == "Breeding" && $0.moveID == 10 })
      let nationalWish = try XCTUnwrap(national.first { $0.method == "Breeding" && $0.moveID == 30 })
      let empty = try XCTUnwrap(national.first { $0.method == "Breeding" && $0.moveID == 31 })
      XCTAssertEqual(fathers[sourceWish.id], [105])
      XCTAssertEqual(fathers[nationalWish.id], [505])
      XCTAssertEqual(fathers[empty.id], [])
    }
  }

  func testRejectsMissingFatherAndAmbiguousSpeciesKey() throws {
    try withInputs { inputs in
      try inputs.write("LearnsetBreeding", #"{"Mr. Mime":{"sword":{"Wish":["Unknown father"]}}}"#)
      XCTAssertThrowsError(try inputs.generator().generate { _, _ in }) {
        XCTAssertTrue(String(describing: $0).contains("Unknown father Unknown father in sword"))
      }
      try inputs.write("LearnsetBreeding", #"{"Mr. Mime":{},"Mr Mime":{}}"#)
      XCTAssertThrowsError(try inputs.generator().generate { _, _ in }) {
        XCTAssertTrue(String(describing: $0).contains("Could not index Mr Mime in Data/LearnsetBreeding.json"))
      }
    }
  }

  private func withInputs(_ body: (Inputs) throws -> Void) throws {
    let root = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString, isDirectory: true)
    defer { try? FileManager.default.removeItem(at: root) }
    try body(Inputs(root: root))
  }

  private struct Inputs {
    let root: URL

    init(root: URL) throws {
      self.root = root
      for directory in ["Research", "Crawlers/Data"] {
        try FileManager.default.createDirectory(
          at: root.appendingPathComponent(directory),
          withIntermediateDirectories: true,
        )
      }
      let mapping = "name\tformFilter\tformNames\nMr. Mime\tboth\t\"Mr. Mime,Galarian Mr. Mime\"\n"
      try Data(mapping.utf8).write(to: root.appendingPathComponent("Research/MoveFormNameMappings.tsv"))
      for file in ["LearnsetLevel3", "LearnsetMachines3", "LearnsetTutoring3", "LearnsetBreeding"] {
        try write(file, "{}")
      }
    }

    func write(_ name: String, _ json: String) throws {
      try Data(json.utf8).write(to: root.appendingPathComponent("Crawlers/Data/\(name).json"))
    }

    func generator() throws -> LearnsetGenerator {
      let options = try DatabaseLoaderOptions(
        repositoryRoot: root,
        inputRoot: root,
        outputDatabase: root.appendingPathComponent("candidate.sqlite"),
      )
      let species = [
        pokemon(1, .sword, "Mr. Mime", 122, 100, ["Mr. Mime", "Galarian Mr. Mime"]),
        pokemon(2, .scarlet, "Mr. Mime", 122, 200, ["Mr. Mime"]),
        pokemon(3, .national, "Mr. Mime", 122, 500, ["Mr. Mime", "Galarian Mr. Mime"]),
        pokemon(105, .sword, "Nidoran♂", 32, 700, ["Nidoran♂"]),
        pokemon(505, .national, "Nidoran♂", 32, 900, ["Nidoran♂"]),
      ]
      let moves = [
        move(10, .sword, "Wish"), move(30, .national, "Wish"), move(11, .sword, "Ice Beam"),
        move(31, .national, "Ice Beam"),
      ]
      let swordTR = NativeMachine(id: 79, dataset: "sword", type: MachineType.tr.intValue, number: 5, moveID: 11)
      return try LearnsetGenerator(
        loader: Helper(options: options),
        pokemon: species,
        moveRows: moves,
        machineRows: [swordTR],
      )
    }

    private func pokemon(
      _ id: Int,
      _ game: Game,
      _ name: String,
      _ index: Int,
      _ firstFormID: Int,
      _ names: [String],
    ) -> CatalogReferenceInputs.PokemonInput {
      let pokemon = NativePokemon(
        id: id,
        dataset: game.rawValue,
        speciesIndex: index,
        name: name,
        canonicalName: name,
        generationIntroduced: 1,
        overallPrimaryType: "Normal",
        overallSecondaryType: nil,
        catchRate: 1,
        levelingRate: "Medium",
        maleRatio: nil,
        eggGroups: "",
        bulbapediaURL: "",
        pokemonDBURL: "",
        formCount: names.count,
        spriteName: "",
      )
      return .init(
        pokemon: pokemon,
        game: game,
        forms: names.enumerated()
          .map { ordinal, name in
            let form = NativePokemonForm(
              id: firstFormID + ordinal,
              pokemonID: id,
              ordinal: ordinal,
              name: name,
              familyName: "",
              species: "",
              pokedexEntry: "",
              primaryType: "Normal",
              secondaryType: nil,
              heightInMeters: 1,
              weightInKilograms: 1,
              color: "White",
              baseFriendship: 1,
              baseExperienceYield: 1,
            )
            func stats(_ role: String) -> NativeFormStats {
              .init(
                formID: form.id,
                role: role,
                hp: 1,
                attack: 1,
                defense: 1,
                specialAttack: 1,
                specialDefense: 1,
                speed: 1,
              )
            }
            return .init(form: form, baseStats: stats("baseStats"), evYield: stats("evYield"), slots: [])
          },
      )
    }

    private func move(_ id: Int, _ game: Game, _ name: String) -> NativeMove {
      .init(
        id: id,
        dataset: game.rawValue,
        moveIndex: name == "Wish" ? 273 : 58,
        name: name,
        canonicalName: name,
        type: "Normal",
        category: "status",
        generationIntroduced: 1,
        accuracy: nil,
        power: nil,
        pp: nil,
        maxPP: nil,
        priority: 0,
        moveDescription: "",
        targetDescription: "",
        targetSelf: false,
        targetAlly1: false,
        targetAlly2: false,
        targetEnemy1: false,
        targetEnemy2: false,
        targetEnemy3: false,
        bulbapediaURL: "",
        pokemonDBURL: "",
      )
    }
  }
}
