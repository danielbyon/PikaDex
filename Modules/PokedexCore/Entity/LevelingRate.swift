//
//  LevelingRate.swift
//
//
//  Created by Daniel Byon on 1/12/20.
//

import Foundation

/// Experience growth curve for a species.
public enum LevelingRate: String, Codable, Hashable {
  case erratic
  case fast
  case fluctuating
  case mediumFast
  case mediumSlow
  case slow
  case unknown
}
