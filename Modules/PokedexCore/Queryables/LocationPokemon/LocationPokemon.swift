//
//  LocationPokemon.swift
//
//
//  Created by Daniel Byon on 10/19/22.
//

import Foundation

/// Encounter details for a Pokémon at a particular location.
public struct LocationPokemon: Queryable {
  /// Filter used when fetching location Pokémon records.
  public typealias Filter = LocationPokemonFilter

  /// Part of the location where the encounter occurs.
  public let area: String
  /// How the player encounters this Pokémon.
  public let captureMethod: CaptureMethod
  /// Additional information about the encounter.
  public let detail: String?
  /// Requirement for this encounter to occur.
  public let encounterCondition: String
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Upper bound of the encounter level range.
  public let levelHigh: Int?
  /// Minimum encounter level, or the negated star count for a raid.
  public let levelLow: Int
  /// Frequency of this encounter.
  public let encounterRate: EncounterRate
  /// Time restriction on this encounter.
  public let timeOfDay: [TimeOfDay]?

  /// Location associated with this record.
  public let location: Location
  /// Pokémon associated with this record.
  public let pokemon: Pokemon

  /// Copies the stored record into a location Pokémon value.
  public init(result: StoredLocationPokemon) {
    self.area = result.area
    self.captureMethod = result.captureMethod
    self.detail = result.detail
    self.encounterCondition = result.encounterCondition
    self.game = result.game
    self.levelHigh = result.levelHigh
    self.levelLow = result.levelLow
    self.encounterRate = result.encounterRate
    self.timeOfDay = result.timeOfDay

    self.location = .init(result: result.location)
    self.pokemon = .init(result: result.pokemon)
  }
}

extension LocationPokemon: Codable {}

extension LocationPokemon: Hashable {}
