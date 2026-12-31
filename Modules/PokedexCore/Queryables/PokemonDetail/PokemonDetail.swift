//
//  PokemonDetail.swift
//
//
//  Created by Daniel Byon on 9/21/22.
//

import Foundation

/// Species details shared across its forms.
public struct PokemonDetail: Queryable {
  /// Filter used when fetching Pokémon detail records.
  public typealias Filter = PokemonDetailFilter

  /// Name used to identify this Pokémon detail.
  public let name: String
  /// Numeric catalog index for this Pokémon detail.
  public let index: Int
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// First generation in which this entry appears.
  public let generationIntroduced: Generation
  /// - Important: MUST have at least one form
  public let forms: [PokemonDetailForm]
  /// Species numbers across the available Pokédexes.
  public let pokedexNumbers: PokedexNumbers
  /// Base capture rate before encounter modifiers.
  public let catchRate: Int
  /// Breeding groups for this species.
  public let eggGroups: [EggGroup]
  /// Experience curve used to determine level.
  public let levelingRate: LevelingRate
  /// Percentage of males, if the species has a gender ratio.
  public let maleRatio: Double?
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: URL
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: URL

  /// Form shown by default in the species detail view.
  public var mainForm: PokemonDetailForm { forms[0] }

  /// Whether the species has more than one form.
  public var hasAlternateForms: Bool { forms.count > 1 }

  /// Percentage of females, if the species has a gender ratio.
  public var femaleRatio: Double? { maleRatio.map { 100.0 - $0 } }

  /// Copies the stored record into a Pokémon detail value.
  public init(result: StoredPokemon) {
    self.name = result.name
    self.index = result.index
    self.game = result.game
    self.generationIntroduced = result.generationIntroduced
    self.forms = result.forms.map(PokemonDetailForm.init)
    self.pokedexNumbers = PokedexNumbers(pokedexNumbers: result.pokedexNumbers)
    self.catchRate = result.catchRate
    self.eggGroups = result.eggGroups
    self.levelingRate = result.levelingRate
    self.maleRatio = result.maleRatio
    self.bulbapediaURL = result.bulbapediaURL
    self.pokemonDBURL = result.pokemonDBURL
  }

  /// Combines species attributes with the default form and reference links.
  public init(
    name: String,
    index: Int,
    game: Game,
    generationIntroduced: Generation,
    forms: [PokemonDetailForm],
    pokedexNumbers: PokedexNumbers,
    catchRate: Int,
    eggGroups: [EggGroup],
    levelingRate: LevelingRate,
    maleRatio: Double? = nil,
    bulbapediaURL: URL,
    pokemonDBURL: URL,
  ) {
    self.name = name
    self.index = index
    self.game = game
    self.generationIntroduced = generationIntroduced
    self.forms = forms
    self.pokedexNumbers = pokedexNumbers
    self.catchRate = catchRate
    self.eggGroups = eggGroups
    self.levelingRate = levelingRate
    self.maleRatio = maleRatio
    self.bulbapediaURL = bulbapediaURL
    self.pokemonDBURL = pokemonDBURL
  }

  /// Returns the number assigned by the requested Pokédex.
  public func number(for pokedex: Pokedex) -> Int { pokedexNumbers.number(for: pokedex) }

  /// Display text for the species number in a given Pokédex.
  public func pokedexNumberString(for pokedex: Pokedex) -> String {
    PokedexNumberFormat.pokemonIndex.format(number(for: pokedex))
  }
}

extension PokemonDetail: Codable {}

extension PokemonDetail: Equatable {}

extension PokemonDetail: Hashable {}
