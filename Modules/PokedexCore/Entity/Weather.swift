//
//  Weather.swift
//  Pokedex
//
//  Created by Daniel Byon on 5/12/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// Weather conditions used by the game.
public enum Weather: String, Codable, Hashable {
  case blizzard
  case clear
  case cloudy
  case fog
  case harshSunlight
  case rain
  case snow
  case thunderstorm
}
