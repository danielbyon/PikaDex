//
//  Machine.swift
//
//
//  Created by Daniel Byon on 10/21/22.
//

import Foundation

/// A numbered machine and the move it teaches.
public struct Machine: Queryable {
  /// Filter used when fetching machine records.
  public typealias Filter = MachineFilter

  /// Number printed on the machine.
  public let number: Int
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Category of machine used to teach the move.
  public let type: MachineType
  /// Move associated with this entry.
  public let move: Move

  /// Copies the stored record into a machine value.
  public init(result: StoredMachine) {
    number = result.number
    game = result.game
    type = result.type
    move = .init(result: result.move)
  }

  /// Pairs the game's numbered machine with its move.
  public init(number: Int, game: Game, type: MachineType, move: Move) {
    self.number = number
    self.game = game
    self.type = type
    self.move = move
  }
}
