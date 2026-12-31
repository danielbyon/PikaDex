//
//  LearnsetBreedingEntry.swift
//
//
//  Created by Daniel Byon on 10/3/22.
//

import Foundation

/// Move inherited through breeding and its possible parents.
public struct LearnsetBreedingEntry: Queryable {
  /// Filter used when fetching learnset breeding entry records.
  public typealias Filter = LearnsetBreedingEntryFilter

  /// Pokémon form that learns the move.
  public let form: LearnsetPokemonForm
  /// Move associated with this entry.
  public let move: Move
  /// Breeding partners that can pass down the move.
  public let fathers: [LearnsetBreedingFather]

  /// Pairs an inherited move with its eligible fathers.
  public init(form: LearnsetPokemonForm, move: Move, fathers: [LearnsetBreedingFather]) {
    self.form = form
    self.move = move
    self.fathers = fathers
  }

  /// Copies the stored record into a learnset breeding entry value.
  public init(result: StoredLearnsetEntry) {
    self.form = .init(result: result.form)
    self.move = .init(result: result.move)
    self.fathers = result.fathers.map(LearnsetBreedingFather.init)
  }
}

extension LearnsetBreedingEntry: Codable {}

extension LearnsetBreedingEntry: Hashable {}

extension LearnsetBreedingEntry: Identifiable {
  /// Identity used to distinguish learnset breeding entry entries.
  public var id: String { "\(form.game) \(form.index) \(form.formIndex) \(move.index) \(fathers.map(\.name))" }
}
