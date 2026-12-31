//
//  StoredStats+Extension.swift
//  Database
//
//  Created by Daniel Byon on 12/18/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Properties
extension StoredStats {
  /// Sum of the six stats.
  public var total: Int { hp + attack + defense + specialAttack + specialDefense + speed }
}

// MARK: - Values
extension StoredStats {
  /// Physical attack stat.
  public var attack: Int {
    get { Int(z_attack) }
    set { z_attack = Int16(newValue) }
  }
  /// Physical defense stat.
  public var defense: Int {
    get { Int(z_defense) }
    set { z_defense = Int16(newValue) }
  }
  /// Hit points.
  public var hp: Int {
    get { Int(z_hp) }
    set { z_hp = Int16(newValue) }
  }
  /// Special attack stat.
  public var specialAttack: Int {
    get { Int(z_specialAttack) }
    set { z_specialAttack = Int16(newValue) }
  }
  /// Special defense stat.
  public var specialDefense: Int {
    get { Int(z_specialDefense) }
    set { z_specialDefense = Int16(newValue) }
  }
  /// Speed stat used in turn ordering.
  public var speed: Int {
    get { Int(z_speed) }
    set { z_speed = Int16(newValue) }
  }
}
