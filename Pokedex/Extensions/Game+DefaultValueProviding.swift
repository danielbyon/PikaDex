//
//  Game+DefaultValueProviding.swift
//  Pokedex
//
//  Created by Daniel Byon on 12/24/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation
import PokedexCore

extension Game: DefaultValueProviding {
  /// Value to use when no preference has been saved.
  public static var defaultValue: Game { .sword }
}
