//
//  AppGroupStorage.swift
//  Pokedex
//
//  Created by Daniel Byon on 12/24/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import AppSupport
import SwiftUI

/// A property backed by the shared app group defaults.
@propertyWrapper
public struct AppGroupStorage<Value>: DynamicProperty where Value: UserDefaultPersistable {
  @AppStorage
  var storedValue: Data?

  /// User defaults key for this preference.
  public let key: String
  /// Value to use when no preference has been saved.
  public let defaultValue: Value

  /// Current preference in the shared defaults store.
  public var wrappedValue: Value {
    get {
      guard let data = storedValue else { return defaultValue }
      do { return try JSONDecoder().decode(Value.self, from: data) } catch { return defaultValue }
    }
    nonmutating set {
      let data = try? JSONEncoder().encode(newValue)
      storedValue = data
    }
  }

  /// Provides a two-way binding for main-actor SwiftUI views.
  @MainActor
  public var projectedValue: Binding<Value> {
    return Binding {
      wrappedValue
    } set: { newValue in
      wrappedValue = newValue
    }
  }

  /// Reads the shared preference with an explicit fallback.
  public init(key: String, defaultValue: Value) {
    self.key = key
    self.defaultValue = defaultValue
    self._storedValue = .init(key, store: .appGroup)
  }

  init(key: String, defaultValue: Value, store: UserDefaults) {
    self.key = key
    self.defaultValue = defaultValue
    self._storedValue = .init(key, store: store)
  }

  /// Uses the explicit fallback when initializing a wrapped property.
  public init(wrappedValue: Value, key: String, defaultValue: Value) {
    self.init(key: key, defaultValue: defaultValue)
  }

  /// Uses the value type's default for an unset key.
  public init(key: String) where Value: DefaultValueProviding { self.init(key: key, defaultValue: Value.defaultValue) }

  /// Uses the type's default when initializing a wrapped property.
  public init(wrappedValue: Value, key: String) where Value: DefaultValueProviding {
    self.init(wrappedValue: wrappedValue, key: key, defaultValue: Value.defaultValue)
  }
}

/// Supplies the fallback for an unset preference.
public protocol DefaultValueProviding { static var defaultValue: Self { get } }

extension Bool: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Bool { false }
}

extension CGFloat: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: CGFloat { 0.0 }
}

extension Double: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Double { 0.0 }
}

extension Int: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Int { 0 }
}

extension Int8: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Int8 { 0 }
}

extension Int16: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Int16 { 0 }
}

extension Int32: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Int32 { 0 }
}

extension Int64: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Int64 { 0 }
}

extension Optional: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Wrapped? { .none }
}
