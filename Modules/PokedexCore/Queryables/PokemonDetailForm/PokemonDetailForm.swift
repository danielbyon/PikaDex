//
//  PokemonForm.swift
//
//
//  Created by Daniel Byon on 9/21/22.
//

import CoreData
import Foundation

/// Attributes, stats and abilities specific to a Pokémon form.
public struct PokemonDetailForm: Queryable {
  /// Filter used when fetching Pokémon detail form records.
  public typealias Filter = PokemonDetailFormFilter

  /// Name used to identify this Pokémon detail form.
  public let name: String
  /// Species name shared by its forms.
  public let pokemonName: String
  /// Base experience awarded for defeating this form.
  public let baseExperienceYield: Int
  /// Starting friendship for this form.
  public let baseFriendship: Int
  /// Pokédex color classification.
  public let color: PokemonColor
  /// Name shared by members of the evolutionary family.
  public let familyName: String
  /// Catalog index of this form within its species.
  public let formIndex: Int
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Height in meters before display conversion.
  public let heightInMeters: Double
  /// Numeric catalog index for this Pokémon detail form.
  public let index: Int
  /// Pokédex text for this form.
  public let pokedexEntry: String
  /// First elemental type.
  public let primaryType: PokemonType
  /// Additional elemental type for a dual-type Pokémon.
  public let secondaryType: PokemonType?
  /// Species description from the Pokédex.
  public let species: String
  /// Weight in kilograms before display conversion.
  public let weightInKilograms: Double
  /// Asset name of the menu sprite.
  public let spriteName: String
  /// Stats before level, training and nature adjustments.
  public let baseStats: Stats
  /// Evolution records associated with this form.
  public let evolutions: [Evolution]?
  /// Effort values awarded for defeating this form.
  public let evYield: Stats
  /// Ability in the hidden slot.
  public let hiddenAbility: Ability?
  /// Ability in the first regular slot.
  public let primaryAbility: Ability?
  /// Ability in the second regular slot.
  public let secondaryAbility: Ability?
  /// Species numbers across the available Pokédexes.
  public let pokedexNumbers: PokedexNumbers

  /// Whether this is the species' default form.
  public var isMainForm: Bool { formIndex == 0 }

  /// Whether abilities are available for this entry.
  public var hasAbilities: Bool { primaryAbility != nil || secondaryAbility != nil || hiddenAbility != nil }

  /// Copies the stored record into a Pokémon detail form value.
  public init(result: StoredPokemonForm) {
    name = result.name
    pokemonName = result.pokemon.name
    baseExperienceYield = result.baseExperienceYield
    baseFriendship = result.baseFriendship
    color = result.color
    familyName = result.familyName
    formIndex = result.formIndex
    game = result.game
    heightInMeters = result.heightInMeters
    index = result.index
    pokedexEntry = result.pokedexEntry
    primaryType = result.primaryType
    secondaryType = result.secondaryType
    species = result.species
    weightInKilograms = result.weightInKilograms
    spriteName = result.spriteName

    baseStats = .init(result.baseStats)
    evolutions = result.evolutions?.map(Evolution.init)
    evYield = .init(result.evYield)
    hiddenAbility = result.hiddenAbility?.toAbility()
    primaryAbility = result.primaryAbility?.toAbility()
    secondaryAbility = result.secondaryAbility?.toAbility()
    pokedexNumbers = .init(pokedexNumbers: result.pokemon.pokedexNumbers)
  }

  /// Combines form-specific details with the species' Pokédex numbers.
  public init(
    name: String,
    pokemonName: String,
    baseExperienceYield: Int,
    baseFriendship: Int,
    color: PokemonColor,
    familyName: String,
    formIndex: Int,
    game: Game,
    heightInMeters: Double,
    index: Int,
    pokedexEntry: String,
    primaryType: PokemonType,
    secondaryType: PokemonType?,
    species: String,
    weightInKilograms: Double,
    spriteName: String,
    baseStats: Stats,
    evolutions: [Evolution]?,
    evYield: Stats,
    hiddenAbility: Ability?,
    primaryAbility: Ability?,
    secondaryAbility: Ability?,
    pokedexNumbers: PokedexNumbers,
  ) {
    self.name = name
    self.pokemonName = pokemonName
    self.baseExperienceYield = baseExperienceYield
    self.baseFriendship = baseFriendship
    self.color = color
    self.familyName = familyName
    self.formIndex = formIndex
    self.game = game
    self.heightInMeters = heightInMeters
    self.index = index
    self.pokedexEntry = pokedexEntry
    self.primaryType = primaryType
    self.secondaryType = secondaryType
    self.species = species
    self.weightInKilograms = weightInKilograms
    self.spriteName = spriteName
    self.baseStats = baseStats
    self.evolutions = evolutions
    self.evYield = evYield
    self.hiddenAbility = hiddenAbility
    self.primaryAbility = primaryAbility
    self.secondaryAbility = secondaryAbility
    self.pokedexNumbers = pokedexNumbers
  }
}

extension PokemonDetailForm: Codable {}

extension PokemonDetailForm: Hashable {}

extension StoredAbility { fileprivate func toAbility() -> Ability { return .init(result: self) } }
