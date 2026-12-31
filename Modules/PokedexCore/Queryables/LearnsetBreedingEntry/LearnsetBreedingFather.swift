//
//  LearnsetBreedingFather.swift
//
//
//  Created by Daniel Byon on 10/3/22.
//

import Foundation

/// A possible father for an inherited move.
public struct LearnsetBreedingFather {
  /// Name used to identify this learnset breeding father.
  public let name: String

  /// Copies the stored record into a learnset breeding father value.
  public init(result: StoredPokemon) { self.name = result.name }
}

extension LearnsetBreedingFather: Codable {}

extension LearnsetBreedingFather: Hashable {}
