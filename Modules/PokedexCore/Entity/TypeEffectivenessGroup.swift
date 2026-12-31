//
//  TypeEffectivenessGroup.swift
//
//
//  Created by Daniel Byon on 12/18/19.
//

import Foundation

/// Types sharing a damage multiplier.
public struct TypeEffectivenessGroup {
  /// Damage multiplier common to these types.
  public let effectiveness: Double
  /// Types in this group.
  public let types: [PokemonType]

  /// Groups types that share the same damage multiplier.
  public init(effectiveness: Double, types: [PokemonType]) {
    self.effectiveness = effectiveness
    self.types = types
  }
}

extension TypeEffectivenessGroup: Equatable {
  /// Compares the damage multiplier and the ordered list of types.
  public static func == (lhs: TypeEffectivenessGroup, rhs: TypeEffectivenessGroup) -> Bool {
    lhs.effectiveness == rhs.effectiveness && lhs.types == rhs.types
  }
}

extension TypeEffectivenessGroup: Hashable {
  /// Hashes the fields used to compare type effectiveness group values.
  public func hash(into hasher: inout Hasher) {
    hasher.combine(effectiveness)
    hasher.combine(types)
  }
}

extension TypeEffectivenessGroup: Identifiable {
  /// Uses `effectiveness` to identify this value.
  public var id: Double { effectiveness }
}
