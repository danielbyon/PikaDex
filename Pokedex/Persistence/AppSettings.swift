//
//  AppSettings.swift
//  Pokedex
//
//  Created by Daniel Byon on 1/26/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import AppSupport
import Combine
import Dependencies
import PokedexCore
import SwiftUI

/// App-owned main-actor settings published to the SwiftUI hierarchy.
@MainActor
public final class AppSettings: ObservableObject {
  /// Game selected for browsing the catalog.
  @AppGroupStorage
  public var currentGame: Game { willSet { objectWillChange.send() } }

  /// Whether to show height in meters.
  @AppGroupStorage
  public var shouldUseMetersForHeight: Bool { willSet { objectWillChange.send() } }

  /// Whether to show weight in kilograms.
  @AppGroupStorage
  public var shouldUseKilogramsForWeight: Bool { willSet { objectWillChange.send() } }

  convenience init() { self.init(userDefaults: .appGroup) }

  /// Creates a settings owner backed by the supplied defaults suite.
  init(userDefaults: UserDefaults) {
    _currentGame = AppGroupStorage(
      key: "com.danielbyon.pokedex.currentGame",
      defaultValue: .sword,
      store: userDefaults,
    )
    _shouldUseMetersForHeight = AppGroupStorage(
      key: "shouldUseMetersForHeight",
      defaultValue: true,
      store: userDefaults,
    )
    _shouldUseKilogramsForWeight = AppGroupStorage(
      key: "shouldUseKilogramsForWeight",
      defaultValue: true,
      store: userDefaults,
    )
  }
}

private enum AppSettingsKey: DependencyKey {
  static var liveValue: AppSettings { fatalError("AppSettings must be supplied by the application composition root.") }

  static var testValue: AppSettings { fatalError("Tests must inject an isolated AppSettings instance.") }
}

extension DependencyValues {
  var appSettings: AppSettings {
    get { self[AppSettingsKey.self] }
    set { self[AppSettingsKey.self] = newValue }
  }
}
