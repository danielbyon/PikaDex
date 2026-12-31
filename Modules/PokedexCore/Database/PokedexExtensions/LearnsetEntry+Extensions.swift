//
//  StoredLearnsetEntry+Extensions.swift
//  Database
//
//  Created by Daniel Byon on 2/17/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

// MARK: - Values
extension StoredLearnsetEntry {
  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Game or aggregate dataset this entry belongs to.
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set { z_game = newValue.rawValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Pokémon form that learns the move.
  public var form: StoredPokemonForm {
    get { z_form! }
    set { z_form = newValue }
  }

  /// Level associated with this entry.
  public var level: Int {
    get { Int(z_level) }
    set { z_level = Int16(newValue) }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Move associated with this entry.
  public var move: StoredMove {
    get { z_move! }
    set { z_move = newValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// How the form can learn the move.
  public var learnsetType: LearnsetType {
    get { LearnsetType(rawValue: z_learnsetType!)! }
    set { z_learnsetType = newValue.rawValue }
  }

  /// Breeding partners that can pass down the move.
  public var fathers: [StoredPokemon] {
    get { z_fathers?.allObjects as? [StoredPokemon] ?? [] }
    set { z_fathers = NSSet(array: newValue) }
  }

  /// Machine that teaches this move.
  public var machine: StoredMachine? {
    get { z_machine }
    set { z_machine = newValue }
  }
}
