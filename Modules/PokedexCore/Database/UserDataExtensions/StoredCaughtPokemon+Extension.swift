//
//  StoredCaughtPokemon+Extensions.swift
//
//
//  Created by Daniel Byon on 11/3/22.
//

import Foundation

extension StoredCaughtPokemon {
  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Name of the specific Pokémon form.
  public var formName: String {
    get { z_formName! }
    set { z_formName = newValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Game or aggregate dataset this entry belongs to.
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set {
      z_game = newValue.rawValue
      i_gameIndex = Int32(newValue.databaseIndex)
    }
  }

  /// Numeric catalog index for this stored caught Pokémon.
  public var index: Int {
    get { Int(z_index) }
    set { z_index = Int64(newValue) }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Species name shared by its forms.
  public var pokemonName: String {
    get { z_pokemonName! }
    set { z_pokemonName = newValue }
  }
}
