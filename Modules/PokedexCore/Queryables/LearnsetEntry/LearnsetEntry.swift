//
//  LearnsetEntry.swift
//
//
//  Created by Daniel Byon on 10/13/22.
//

import SwiftUI

/// Presentation details for a move a form can learn.
public struct LearnsetEntry: Queryable {
  /// Filter used when fetching learnset entry records.
  public typealias Filter = LearnsetEntryFilter

  /// Primary text shown in the row.
  public let text: String
  /// Secondary label for an alternate form.
  public let subtext: String?
  /// Level, machine or breeding information for the move.
  public let detailText: String?
  /// Asset name for the full image.
  public let imageName: String?
  /// Form that can learn the move.
  public let pokemonForm: LearnsetPokemonForm
  /// Move associated with this entry.
  public let move: Move
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game

  /// Copies the stored record into a learnset entry value.
  public init(result: StoredLearnsetEntry) {
    switch result.learnsetType {
    case .level:
      let level = result.level
      let form = LearnsetPokemonForm(result: result.form)
      //            let move = Move(result: result.move)
      let detailText = level >= 0 ? "Lv.\(PokedexNumberFormat.twoDigit.format(level))" : "Evo."

      self.init(
        text: "\(PokedexNumberFormat.pokemonIndex.format(form.index)) \(form.name)",
        subtext: form.name == form.formName ? nil : form.formName,
        detailText: detailText,
        imageName: form.spriteName,
        pokemonForm: form,
        move: .init(result: result.move),
        game: form.game,
      )
    case .machine:
      let form = LearnsetPokemonForm(result: result.form)
      // A machine learnset entry must reference a machine.
      // swift-format-ignore: NeverForceUnwrap
      let machine = result.machine!
      let number = machine.number
      let type = machine.type
      //            let move = Move(result: machine.move)
      let detailText = "\(type.rawValue) \(PokedexNumberFormat.twoDigit.format(number))"

      self.init(
        text: "\(PokedexNumberFormat.pokemonIndex.format(form.index)) \(form.name)",
        subtext: form.name == form.formName ? nil : form.formName,
        detailText: detailText,
        imageName: form.spriteName,
        pokemonForm: form,
        move: .init(result: result.move),
        game: form.game,
      )
    case .breeding:
      let form = LearnsetPokemonForm(result: result.form)
      //            let move = Move(result: result.move)
      //            let fathers = result.fathers.map(LearnsetBreedingFather.init)

      self.init(
        text: "\(PokedexNumberFormat.pokemonIndex.format(form.index)) \(form.name)",
        subtext: form.name == form.formName ? nil : form.formName,
        detailText: result.fathers.compactMap { $0.name }.sorted().joined(separator: ", "),
        imageName: form.spriteName,
        pokemonForm: form,
        move: .init(result: result.move),
        game: form.game,
      )
    case .tutoring:
      let form = LearnsetPokemonForm(result: result.form)
      //            let move = Move(result: result.move)

      self.init(
        text: "\(PokedexNumberFormat.pokemonIndex.format(form.index)) \(form.name)",
        subtext: form.name == form.formName ? nil : form.formName,
        detailText: nil,
        imageName: form.spriteName,
        pokemonForm: form,
        move: .init(result: result.move),
        game: form.game,
      )
    }
  }

  /// Creates a learnset row with display text and its underlying form and move.
  public init(
    text: String,
    subtext: String?,
    detailText: String?,
    imageName: String?,
    pokemonForm: LearnsetPokemonForm,
    move: Move,
    game: Game,
  ) {
    self.text = text
    self.subtext = subtext
    self.detailText = detailText
    self.imageName = imageName
    self.pokemonForm = pokemonForm
    self.move = move
    self.game = game
  }
}

extension LearnsetEntry: Identifiable {
  /// Identity used to distinguish learnset entry entries.
  public var id: String {
    "\(text) \(pokemonForm.name) \(pokemonForm.formName) \(subtext ?? "") \(detailText ?? "") \(move.name) \(game.rawValue)"
  }
}
