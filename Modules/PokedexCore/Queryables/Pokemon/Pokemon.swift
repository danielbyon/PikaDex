//
//  Pokemon.swift
//  Pokedex
//
//  Created by Daniel Byon on 10/19/21.
//  Copyright © 2021 Daniel Byon. All rights reserved.
//

import Foundation

/// Species summary for the selected game.
public struct Pokemon: Queryable {
  /// Filter used when fetching Pokémon records.
  public typealias Filter = PokemonFilter

  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// First generation in which this entry appears.
  public let generationIntroduced: Generation
  /// Numeric catalog index for this Pokémon.
  public let index: Int
  /// Name used to identify this Pokémon.
  public let name: String
  /// First elemental type.
  public let primaryType: PokemonType
  /// Additional elemental type for a dual-type Pokémon.
  public let secondaryType: PokemonType?
  /// Asset name of the menu sprite.
  public let spriteName: String
  /// Species numbers across the available Pokédexes.
  public let pokedexNumbers: PokedexNumbers

  /// Copies the stored record into a Pokémon value.
  public init(result: StoredPokemon) {
    self.game = result.game
    self.generationIntroduced = result.generationIntroduced
    self.index = result.index
    self.name = result.name
    self.primaryType = result.primaryType
    self.secondaryType = result.secondaryType
    self.spriteName = result.spriteName
    self.pokedexNumbers = PokedexNumbers(pokedexNumbers: result.pokedexNumbers)
  }

  /// Builds a species summary with its types, sprite and Pokédex numbers.
  public init(
    game: Game,
    generationIntroduced: Generation,
    index: Int,
    name: String,
    primaryType: PokemonType,
    secondaryType: PokemonType?,
    spriteName: String,
    pokedexNumbers: PokedexNumbers,
  ) {
    self.game = game
    self.generationIntroduced = generationIntroduced
    self.index = index
    self.name = name
    self.primaryType = primaryType
    self.secondaryType = secondaryType
    self.spriteName = spriteName
    self.pokedexNumbers = pokedexNumbers
  }

  /// Returns the number assigned by the requested Pokédex.
  public func number(for pokedex: Pokedex) -> Int { pokedexNumbers.number(for: pokedex) }
}

extension Pokemon: Codable {}

extension Pokemon: Hashable {}
