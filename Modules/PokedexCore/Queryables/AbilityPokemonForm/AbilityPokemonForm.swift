//
//  AbilityPokemonForm.swift
//
//
//  Created by Daniel Byon on 9/28/22.
//

import Foundation

/// A form returned when looking up Pokémon by ability.
public struct AbilityPokemonForm: Queryable {
  /// Filter used when fetching ability Pokémon form records.
  public typealias Filter = AbilityPokemonFormFilter

  /// Name used to identify this ability Pokémon form.
  public let name: String
  /// Species name shared by its forms.
  public let pokemonName: String
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// First elemental type.
  public let primaryType: PokemonType
  /// Additional elemental type for a dual-type Pokémon.
  public let secondaryType: PokemonType?
  /// Asset name of the menu sprite.
  public let spriteName: String
  /// Species numbers across the available Pokédexes.
  public let pokedexNumbers: PokedexNumbers

  /// Copies the stored record into an ability Pokémon form value.
  public init(result: StoredPokemonForm) {
    name = result.name
    pokemonName = result.pokemon.name
    game = result.game
    primaryType = result.primaryType
    secondaryType = result.secondaryType
    spriteName = result.spriteName
    pokedexNumbers = .init(pokedexNumbers: result.pokemon.pokedexNumbers)
  }
}

extension AbilityPokemonForm: Codable {}

extension AbilityPokemonForm: Hashable {}
