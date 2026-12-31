//
//  Pocket.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/26/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// Bag compartment used to group items.
public enum Pocket: String {
  case battle = "battle items"
  case berry = "berries"
  case berryPouch = "berry pouch"
  case candyJar = "candy jar"
  case catchingPocket = "catching pocket"
  case ingredients = "ingredients"
  case items = "items"
  case key = "key items"
  case machines = "machines"
  case medicine = "medicine"
  case none = "none"
  case otherItems = "other items"
  case picnic = "picnic items"
  case pokeBalls = "poké balls"
  case treasures = "treasures"
  case zCrystals = "z-crystals"
}

extension Pocket: Codable {}

extension Pocket: Hashable {}
