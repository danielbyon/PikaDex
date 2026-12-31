//
//  CaughtPokemon.swift
//
//
//  Created by Daniel Byon on 11/4/22.
//

import CoreData
import Foundation

/// A record of a Pokémon caught in one game.
public struct CaughtPokemon: Queryable {
  /// Filter used when fetching caught Pokémon records.
  public typealias Filter = CaughtPokemonFilter

  /// Species name shared by its forms.
  public let pokemonName: String
  /// Name of the specific Pokémon form.
  public let formName: String
  /// Numeric catalog index for this caught Pokémon.
  public let index: Int
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game

  /// Copies the stored record into a caught Pokémon value.
  public init(result: Filter.ResultType) {
    pokemonName = result.pokemonName
    formName = result.formName
    index = result.index
    game = result.game
  }

  /// Marks a species from the list as caught.
  public init(pokemon: Pokemon) {
    pokemonName = pokemon.name
    formName = pokemon.name // TODO: Do we support forms?
    index = pokemon.index
    game = pokemon.game
  }

  /// Creates a caught record from the Pokémon detail page.
  public init(pokemonDetail: PokemonDetail) {
    pokemonName = pokemonDetail.name
    formName = pokemonDetail.name // TODO: Do we support forms?
    index = pokemonDetail.index
    game = pokemonDetail.game
  }
}

extension CaughtPokemon: Codable {}

extension CaughtPokemon: Hashable {}

extension CaughtPokemon: Persistable {
  /// Inserts a managed record for this value into the supplied context.
  public func makeModelObject(context: NSManagedObjectContext) -> StoredCaughtPokemon {
    let object = StoredCaughtPokemon(context: context)
    object.pokemonName = pokemonName
    object.formName = formName
    object.index = index
    object.game = game
    return object
  }
}
