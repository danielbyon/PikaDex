//
//  LearnsetMachineEntry.swift
//
//
//  Created by Daniel Byon on 10/3/22.
//

import Foundation

/// Move taught to a form by a machine.
public struct LearnsetMachineEntry: Queryable {
  /// Filter used when fetching learnset machine entry records.
  public typealias Filter = LearnsetMachineEntryFilter

  /// Pokémon form that learns the move.
  public let form: LearnsetPokemonForm
  /// Number printed on the machine.
  public let number: Int
  /// Machine category associated with this number.
  public let type: MachineType
  /// Move associated with this entry.
  public let move: Move

  /// Records which machine teaches the move to this form.
  public init(form: LearnsetPokemonForm, number: Int, type: MachineType, move: Move) {
    self.form = form
    self.number = number
    self.type = type
    self.move = move
  }

  /// Copies the stored record into a learnset machine entry value.
  public init(result: StoredLearnsetEntry) {
    self.form = .init(result: result.form)
    // A machine learnset entry must reference a machine.
    // swift-format-ignore: NeverForceUnwrap
    self.number = result.machine!.number
    // swift-format-ignore: NeverForceUnwrap
    self.type = result.machine!.type
    // swift-format-ignore: NeverForceUnwrap
    self.move = .init(result: result.machine!.move)
  }
}

extension LearnsetMachineEntry: Codable {}

extension LearnsetMachineEntry: Hashable {}

extension LearnsetMachineEntry: Identifiable {
  /// Identity used to distinguish learnset machine entry entries.
  public var id: String { "\(form.game) \(form.index) \(form.formIndex) \(number) \(type) \(move.index)" }
}
