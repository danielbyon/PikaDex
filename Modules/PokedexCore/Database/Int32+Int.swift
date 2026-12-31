//
//  Int32+Int.swift
//  Pokedex
//
//  Created by Daniel Byon on 2/29/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

extension Int32 {
  /// Converts the stored integer to the platform integer type.
  public func toInt() -> Int { Int(self) }
}

extension Int {
  /// Converts the value to a signed 32-bit database field.
  public func toInt32() -> Int32 { Int32(self) }
}
