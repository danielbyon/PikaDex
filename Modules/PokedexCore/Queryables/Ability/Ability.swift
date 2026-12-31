//
//  Ability.swift
//
//
//  Created by Daniel Byon on 9/22/22.
//

import Foundation

/// A Pokémon ability and its descriptions across games.
public struct Ability: Queryable {
  /// Filter used when fetching ability records.
  public typealias Filter = AbilityFilter

  /// First generation in which this entry appears.
  public let generationIntroduced: Generation
  /// Numeric catalog index for this ability.
  public let index: Int
  /// Name used to identify this ability.
  public let name: String
  /// Ability text keyed by game.
  public let descriptions: [Game: String]
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: URL
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: URL

  /// Copies the stored record into an ability value.
  public init(result: StoredAbility) {
    generationIntroduced = result.generationIntroduced
    index = result.index
    name = result.name
    descriptions = Game.allDatasets.reduce(into: [:]) { partialResult, game in
      partialResult[game] = result.description(forGame: game)
    }
    bulbapediaURL = result.bulbapediaURL
    pokemonDBURL = result.pokemonDBURL
  }

  /// Combines ability metadata with the descriptions for each game.
  public init(
    generationIntroduced: Generation,
    index: Int,
    name: String,
    descriptions: [Game: String],
    bulbapediaURL: URL,
    pokemonDBURL: URL,
  ) {
    self.generationIntroduced = generationIntroduced
    self.index = index
    self.name = name
    self.descriptions = descriptions
    self.bulbapediaURL = bulbapediaURL
    self.pokemonDBURL = pokemonDBURL
  }

  /// Ability text for the specified game.
  public subscript(game: Game) -> String? { descriptions[game] }
}

extension Ability: Codable {}

extension Ability: Hashable {}
