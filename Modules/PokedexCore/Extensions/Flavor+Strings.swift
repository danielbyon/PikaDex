//
//  Flavor+Strings.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/23/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

extension Flavor {
  /// Display title for this flavor.
  public var title: String { rawValue.capitalized }
}
