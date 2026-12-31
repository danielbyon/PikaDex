//
//  LearnsetLevelEntry.swift
//
//
//  Created by Daniel Byon on 10/3/22.
//

import Foundation

/// Move learned by a form at a particular level.
public struct LearnsetLevelEntry: Queryable {
  /// Filter used when fetching learnset level entry records.
  public typealias Filter = LearnsetLevelEntryFilter

  /// Level associated with this entry.
  public let level: Int
  /// Pokémon form that learns the move.
  public let form: LearnsetPokemonForm
  /// Move associated with this entry.
  public let move: Move

  /// Copies the stored record into a learnset level entry value.
  public init(result: Filter.ResultType) {
    level = result.level
    form = .init(result: result.form)
    move = .init(result: result.move)
  }

  init(level: Int, form: LearnsetPokemonForm, move: Move) {
    self.level = level
    self.form = form
    self.move = move
  }
}

extension LearnsetLevelEntry: Codable {}

extension LearnsetLevelEntry: Hashable {}

extension LearnsetLevelEntry: Identifiable {
  /// Identity used to distinguish learnset level entry entries.
  public var id: String { "\(level) \(form.game) \(form.index) \(form.formIndex) \(move.index)" }
}
