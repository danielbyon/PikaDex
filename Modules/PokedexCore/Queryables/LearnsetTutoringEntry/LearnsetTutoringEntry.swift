//
//  LearnsetTutoringEntry.swift
//
//
//  Created by Daniel Byon on 10/3/22.
//

import Foundation

/// Move taught to a form by a tutor.
public struct LearnsetTutoringEntry: Queryable {
  /// Filter used when fetching learnset tutoring entry records.
  public typealias Filter = LearnsetTutoringEntryFilter

  /// Pokémon form that learns the move.
  public let form: LearnsetPokemonForm
  /// Move associated with this entry.
  public let move: Move

  /// Records a move a tutor can teach to this form.
  public init(form: LearnsetPokemonForm, move: Move) {
    self.form = form
    self.move = move
  }

  /// Copies the stored record into a learnset tutoring entry value.
  public init(result: StoredLearnsetEntry) {
    self.form = .init(result: result.form)
    self.move = .init(result: result.move)
  }
}

extension LearnsetTutoringEntry: Codable {}

extension LearnsetTutoringEntry: Hashable {}

extension LearnsetTutoringEntry: Identifiable {
  /// Identity used to distinguish learnset tutoring entry entries.
  public var id: String { "\(form.game) \(form.index) \(form.formIndex) \(move.index)" }
}
