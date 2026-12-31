//
//  StoredPokemonForm+Image.swift
//  Pokedex
//
//  Created by Daniel Byon on 1/23/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

extension StoredPokemonForm {
  /// Asset name of the menu sprite.
  public var spriteName: String {
    PokemonImageNameFormatter.menuSpriteName(forPokemonName: pokemon.name, formName: name, index: index)
  }

  /// Asset name for the full image.
  public var imageName: String {
    PokemonImageNameFormatter.imageName(forPokemonName: pokemon.name, formName: name, index: index)
  }
}
