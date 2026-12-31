//
//  File.swift
//
//
//  Created by Daniel Byon on 12/4/19.
//

import Foundation

/// Battle matchups for a single type or a pair of types.
public struct TypeEffectiveness {
  /// First type in the matchup.
  public let primary: PokemonType
  /// Optional second type in the matchup.
  public let secondary: PokemonType?

  /// Direction of the type matchup.
  public enum Kind: String, CaseIterable, Identifiable {
    case offense = "Offense"
    case defense = "Defense"

    /// Uses `rawValue` to identify this value.
    public var id: String { rawValue }
  }

  /// Uses the primary type alone when no secondary type is supplied.
  public init(primary: PokemonType, secondary: PokemonType?) {
    self.primary = primary
    self.secondary = secondary
  }

  /// Damage multiplier for the offensive matchup in this generation.
  public subscript(offense offenseType: PokemonType, generation: Generation) -> Double {
    offense(for: offenseType, generation: generation)
  }

  /// Damage multiplier for the defensive matchup in this generation.
  public subscript(defense defenseType: PokemonType, generation: Generation) -> Double {
    defense(for: defenseType, generation: generation)
  }

  /// Returns the offensive matchup for the given generation.
  public func offense(for opposing: PokemonType, generation: Generation) -> Double {
    var retVal = primary.offense(for: opposing, generation: generation)
    if let secondary = secondary { retVal *= secondary.offense(for: opposing, generation: generation) }
    return retVal
  }

  /// Returns the defensive matchup for the given generation.
  public func defense(for opposing: PokemonType, generation: Generation) -> Double {
    var retVal = primary.defense(for: opposing, generation: generation)
    if let secondary = secondary { retVal *= secondary.defense(for: opposing, generation: generation) }
    return retVal
  }

  /// Groups offensive matchups by damage multiplier.
  public func groupedOffenseTypes(generation: Generation) -> [TypeEffectivenessGroup] {
    var grouped: [Double: [PokemonType]] = [:]
    for type in PokemonType.allCases {
      let value = self.offense(for: type, generation: generation)
      guard value >= 0 else { continue }
      if let existingGroup = grouped[value] { grouped[value] = existingGroup + [type] } else { grouped[value] = [type] }
    }
    return grouped.map { TypeEffectivenessGroup(effectiveness: $0.key, types: $0.value) }
  }

  /// Groups defensive matchups by damage multiplier.
  public func groupedDefenseTypes(generation: Generation) -> [TypeEffectivenessGroup] {
    var grouped: [Double: [PokemonType]] = [:]
    for type in PokemonType.allCases {
      let value = self.defense(for: type, generation: generation)
      guard value >= 0 else { continue }
      if let existingGroup = grouped[value] { grouped[value] = existingGroup + [type] } else { grouped[value] = [type] }
    }
    return grouped.map { TypeEffectivenessGroup(effectiveness: $0.key, types: $0.value) }
  }
}
