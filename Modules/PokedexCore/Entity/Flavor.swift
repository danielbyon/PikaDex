//
//  Flavor.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/23/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// Taste associated with berries and nature preferences.
public enum Flavor: String, Codable, Equatable, Hashable, Sendable {
  case bitter
  case dry
  case sour
  case spicy
  case sweet
}
