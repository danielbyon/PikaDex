//
//  MoveDetail.swift
//
//
//  Created by Daniel Byon on 9/29/22.
//

import Foundation

/// Identifies a move in the selected game.
public struct MoveDetail: Queryable {
  /// Filter used when fetching move detail records.
  public typealias Filter = MoveDetailFilter

  /// Name used to identify this move detail.
  public let name: String
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Numeric catalog index for this move detail.
  public let index: Int

  /// Copies the stored record into a move detail value.
  public init(result: StoredMove) {
    self.name = result.name
    self.game = result.game
    self.index = result.index
  }

  /// Identifies a move by name and index within one game.
  public init(name: String, game: Game, index: Int) {
    self.name = name
    self.game = game
    self.index = index
  }
}

extension MoveDetail: Codable {}

extension MoveDetail: Hashable {}
