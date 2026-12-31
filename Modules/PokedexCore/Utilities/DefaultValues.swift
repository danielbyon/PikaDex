//
//  DefaultValues.swift
//  Database
//
//  Created by Daniel Byon on 12/18/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import Foundation

#if DEBUG
  /// Fallback string for a missing stored value.
  public let _missingString = "🤬 MISSING WTF 🤬"
#else
  /// Fallback string for a missing stored value.
  public let _missingString = ""
#endif

/// Fallback int for a missing stored value.
public let _missingInt = -1001
/// Fallback int16 for a missing stored value.
public let _missingInt16: Int16 = -1001
/// Fallback double for a missing stored value.
public let _missingDouble = -1001.0
