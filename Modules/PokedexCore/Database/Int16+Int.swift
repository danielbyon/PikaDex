//
//  Int16+Int.swift
//  PokedexCore
//
//  Created by Daniel Byon on 1/29/23.
//  Copyright © 2023 Daniel Byon. All rights reserved.
//

import Foundation

extension Int16 {
  /// Converts the stored integer to the platform integer type.
  public func toInt() -> Int { Int(self) }
}

extension Int {
  /// Converts the value to a signed 16-bit database field.
  public func toInt16() -> Int16 { Int16(self) }
}
