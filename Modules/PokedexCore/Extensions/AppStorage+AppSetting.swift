//
//  AppStorage+AppSetting.swift
//
//
//  Created by Daniel Byon on 9/22/22.
//

import SwiftUI

extension AppStorage {
  // MARK: String

  /// Binds the String setting to its key in the chosen defaults store.
  public init(wrappedValue: Value, _ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value == String { self.init(wrappedValue: wrappedValue, appSetting.key, store: store) }

  /// Binds the optional String setting to its key in the chosen defaults store.
  public init(_ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup) where Value == String? {
    self.init(appSetting.key, store: store)
  }

  // MARK: RawRepresentable Int

  /// Binds the Int setting to its key in the chosen defaults store.
  public init(wrappedValue: Value, _ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value: RawRepresentable, Value.RawValue == Int {
    self.init(wrappedValue: wrappedValue, appSetting.key, store: store)
  }

  /// Binds the optional Int setting to its key in the chosen defaults store.
  public init<R>(_ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value == R?, R: RawRepresentable, R.RawValue == Int { self.init(appSetting.key, store: store) }

  // MARK: Data

  /// Binds the Data setting to its key in the chosen defaults store.
  public init(wrappedValue: Value, _ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value == Data { self.init(wrappedValue: wrappedValue, appSetting.key, store: store) }

  /// Binds the optional Data setting to its key in the chosen defaults store.
  public init(_ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup) where Value == Data? {
    self.init(appSetting.key, store: store)
  }

  // MARK: Int

  /// Binds the Int setting to its key in the chosen defaults store.
  public init(wrappedValue: Value, _ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value == Int { self.init(wrappedValue: wrappedValue, appSetting.key, store: store) }

  /// Binds the optional Int setting to its key in the chosen defaults store.
  public init(_ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup) where Value == Int? {
    self.init(appSetting.key, store: store)
  }

  // MARK: RawRepresentable String

  /// Binds the String setting to its key in the chosen defaults store.
  public init(wrappedValue: Value, _ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value: RawRepresentable, Value.RawValue == String {
    self.init(wrappedValue: wrappedValue, appSetting.key, store: store)
  }

  /// Binds the optional String setting to its key in the chosen defaults store.
  public init<R>(_ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value == R?, R: RawRepresentable, R.RawValue == String { self.init(appSetting.key, store: store) }

  // MARK: URL

  /// Binds the URL setting to its key in the chosen defaults store.
  public init(wrappedValue: Value, _ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value == URL { self.init(wrappedValue: wrappedValue, appSetting.key, store: store) }

  /// Binds the optional URL setting to its key in the chosen defaults store.
  public init(_ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup) where Value == URL? {
    self.init(appSetting.key, store: store)
  }

  // MARK: Double

  /// Binds the Double setting to its key in the chosen defaults store.
  public init(wrappedValue: Value, _ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value == Double { self.init(wrappedValue: wrappedValue, appSetting.key, store: store) }

  /// Binds the optional Double setting to its key in the chosen defaults store.
  public init(_ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup) where Value == Double? {
    self.init(appSetting.key, store: store)
  }

  // MARK: Bool

  /// Binds the Bool setting to its key in the chosen defaults store.
  public init(wrappedValue: Value, _ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup)
  where Value == Bool { self.init(wrappedValue: wrappedValue, appSetting.key, store: store) }

  /// Binds the optional Bool setting to its key in the chosen defaults store.
  public init(_ appSetting: AppSetting<Value>, store: UserDefaults? = .appGroup) where Value == Bool? {
    self.init(appSetting.key, store: store)
  }
}
