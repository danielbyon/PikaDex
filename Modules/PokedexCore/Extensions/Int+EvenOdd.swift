//
//  Int+EvenOdd.swift
//  Pokedex
//
//  Created by Daniel Byon on 6/2/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

extension Int {
  /// Whether the integer is divisible by two.
  public var isEven: Bool { self % 2 == 0 }

  /// Whether the integer has a nonzero remainder when divided by two.
  public var isOdd: Bool { !isEven }
}
