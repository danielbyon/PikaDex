//
//  Move.swift
//
//
//  Created by Daniel Byon on 9/29/22.
//

import Foundation

/// A move's battle properties and targeting information.
public struct Move: Queryable {
  /// Filter used when fetching move records.
  public typealias Filter = MoveFilter

  /// Name used to identify this move.
  public let name: String
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// First generation in which this entry appears.
  public let generationIntroduced: Generation
  /// Numeric catalog index for this move.
  public let index: Int
  /// Type associated with this move entry.
  public let type: PokemonType
  /// Damage class of the move.
  public let category: MoveCategory
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: URL
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: URL

  /// Base accuracy recorded for the move.
  public let accuracy: Int?
  /// Maximum power points after PP upgrades.
  public let maxPP: Int?
  /// Effect text for the move.
  public let moveDescription: String
  /// Base power recorded for the move.
  public let power: Int?
  /// Initial power points for the move.
  public let pp: Int?
  /// Turn order modifier for the move.
  public let priority: Int
  /// Targeting flag for ally position 1.
  public let targetAlly1: Bool
  /// Targeting flag for ally position 2.
  public let targetAlly2: Bool
  /// Description of the move's targeting pattern.
  public let targetDescription: String
  /// Targeting flag for opponent position 1.
  public let targetEnemy1: Bool
  /// Targeting flag for opponent position 2.
  public let targetEnemy2: Bool
  /// Targeting flag for opponent position 3.
  public let targetEnemy3: Bool
  /// Whether the move can target its user.
  public let targetSelf: Bool

  /// Copies the stored record into a move value.
  public init(result: StoredMove) {
    self.name = result.name
    self.game = result.game
    self.generationIntroduced = result.generationIntroduced
    self.index = result.index
    self.type = result.type
    self.category = result.category
    self.bulbapediaURL = result.bulbapediaURL
    self.pokemonDBURL = result.pokemonDBURL
    self.accuracy = result.accuracy
    self.maxPP = result.maxPP
    self.moveDescription = result.moveDescription
    self.power = result.power
    self.pp = result.pp
    self.priority = result.priority
    self.targetAlly1 = result.targetAlly1
    self.targetAlly2 = result.targetAlly2
    self.targetDescription = result.targetDescription
    self.targetEnemy1 = result.targetEnemy1
    self.targetEnemy2 = result.targetEnemy2
    self.targetEnemy3 = result.targetEnemy3
    self.targetSelf = result.targetSelf
  }

  /// Combines a move's battle properties, targets and reference links.
  public init(
    name: String,
    game: Game,
    generationIntroduced: Generation,
    index: Int,
    type: PokemonType,
    category: MoveCategory,
    bulbapediaURL: URL,
    pokemonDBURL: URL,
    accuracy: Int? = nil,
    maxPP: Int? = nil,
    moveDescription: String,
    power: Int? = nil,
    pp: Int? = nil,
    priority: Int,
    targetAlly1: Bool,
    targetAlly2: Bool,
    targetDescription: String,
    targetEnemy1: Bool,
    targetEnemy2: Bool,
    targetEnemy3: Bool,
    targetSelf: Bool,
  ) {
    self.name = name
    self.game = game
    self.generationIntroduced = generationIntroduced
    self.index = index
    self.type = type
    self.category = category
    self.bulbapediaURL = bulbapediaURL
    self.pokemonDBURL = pokemonDBURL
    self.accuracy = accuracy
    self.maxPP = maxPP
    self.moveDescription = moveDescription
    self.power = power
    self.pp = pp
    self.priority = priority
    self.targetAlly1 = targetAlly1
    self.targetAlly2 = targetAlly2
    self.targetDescription = targetDescription
    self.targetEnemy1 = targetEnemy1
    self.targetEnemy2 = targetEnemy2
    self.targetEnemy3 = targetEnemy3
    self.targetSelf = targetSelf
  }
}

extension Move: Codable {}

extension Move: CustomDebugStringConvertible {
  /// Additional details for debugging.
  public var debugDescription: String {
    [name, game.rawValue, "\(index)", type.rawValue, category.rawValue].joined(separator: ", ")
  }
}

extension Move: Hashable {}
