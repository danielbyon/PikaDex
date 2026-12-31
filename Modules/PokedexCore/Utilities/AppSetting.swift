//
//  AppSetting.swift
//
//
//  Created by Daniel Byon on 9/22/22.
//

import Foundation

/// Identifies a user preference by its persistence key.
public struct AppSetting<T>: Sendable {
  /// Key used to identify this app setting value.
  public let key: String
}

extension AppSetting where T == Bool {
  /// Whether to show height in meters.
  public static let shouldUseMetersForHeight = AppSetting(key: "shouldUseMetersForHeight")

  /// Whether to show weight in kilograms.
  public static let shouldUseKilogramsForWeight = AppSetting(key: "shouldUseKilogramsForWeight")
}

extension AppSetting where T: RawRepresentable, T.RawValue == String {
  /// Game selected for browsing the catalog.
  public static var currentGame: AppSetting { AppSetting(key: "com.danielbyon.pokedex.currentGame") }
}

extension AppSetting where T == Data? {
  /// Preferred order of sections on a Pokémon's detail page.
  public static var pokemonDetailOrdering: AppSetting { AppSetting(key: "PokemonDetailOrdering") }
}
