//
//  LearnsetPokemonForm.swift
//
//
//  Created by Daniel Byon on 10/3/22.
//

import Foundation

/// Form information displayed alongside a learnable move.
public struct LearnsetPokemonForm {
  /// Name used to identify this learnset Pokémon form.
  public let name: String
  /// Name of the specific Pokémon form.
  public let formName: String
  /// Numeric catalog index for this learnset Pokémon form.
  public let index: Int
  /// Catalog index of this form within its species.
  public let formIndex: Int
  /// First elemental type.
  public let primaryType: PokemonType
  /// Additional elemental type for a dual-type Pokémon.
  public let secondaryType: PokemonType?
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Asset name of the menu sprite.
  public let spriteName: String
  /// Species numbers across the available Pokédexes.
  public let pokedexNumbers: PokedexNumbers

  /// Copies the stored record into a learnset Pokémon form value.
  public init(result: StoredPokemonForm) {
    self.name = result.pokemon.name
    self.formName = result.name
    self.index = result.index
    self.formIndex = result.formIndex
    self.primaryType = result.primaryType
    self.secondaryType = result.secondaryType
    self.game = result.game
    self.spriteName = result.spriteName
    self.pokedexNumbers = .init(pokedexNumbers: result.pokemon.pokedexNumbers)
  }
}

extension LearnsetPokemonForm: Codable {}

extension LearnsetPokemonForm: Hashable {}
