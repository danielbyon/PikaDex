//
//  Stats.swift
//
//
//  Created by Daniel Byon on 9/21/22.
//

import Foundation

/// The six stats of a Pokémon.
public struct Stats {
  /// Physical attack stat.
  public let attack: Int
  /// Physical defense stat.
  public let defense: Int
  /// Hit points.
  public let hp: Int
  /// Special attack stat.
  public let specialAttack: Int
  /// Special defense stat.
  public let specialDefense: Int
  /// Speed stat used in turn ordering.
  public let speed: Int

  init(_ result: StoredStats) {
    attack = result.attack
    defense = result.defense
    hp = result.hp
    specialAttack = result.specialAttack
    specialDefense = result.specialDefense
    speed = result.speed
  }

  /// Groups the six stat values for a form.
  public init(attack: Int, defense: Int, hp: Int, specialAttack: Int, specialDefense: Int, speed: Int) {
    self.attack = attack
    self.defense = defense
    self.hp = hp
    self.specialAttack = specialAttack
    self.specialDefense = specialDefense
    self.speed = speed
  }
}

extension Stats: Codable {}

extension Stats: Hashable {}
