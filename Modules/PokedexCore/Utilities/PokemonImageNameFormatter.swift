//
//  PokemonImageNameFormatter.swift
//  Pokedex
//
//  Created by Daniel Byon on 12/8/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// Resolves Pokémon artwork and sprite asset names.
public enum PokemonImageNameFormatter {
  /// Asset name for the full image.
  public static func imageName(forPokemonName pokemonName: String, formName: String, index: Int) -> String {
    resolvedName(forPokemonName: pokemonName, formName: formName, index: index, suffix: "-image")
  }

  /// Returns the menu sprite asset name for a species and form.
  public static func menuSpriteName(forPokemonName pokemonName: String, formName: String, index: Int) -> String {
    resolvedName(forPokemonName: pokemonName, formName: formName, index: index, suffix: "-menusprite")
  }

  private static func resolvedName(
    forPokemonName pokemonName: String,
    formName: String,
    index: Int,
    suffix: String,
  ) -> String {
    var retVal = PokedexNumberFormat.pokemonIndex.format(index)
    if formName != pokemonName {
      let sanitizedName = formName.replacingOccurrences(of: " ", with: "-")
      retVal += "-\(sanitizedName)"
    }
    retVal += suffix
    return retVal
  }
}
