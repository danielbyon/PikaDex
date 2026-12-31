//
//  Stats+UIColor.swift
//
//
//  Created by Daniel Byon on 10/16/22.
//

import SwiftUI

extension Stats {
  // Keep the compiler’s color-literal precision for this palette.
  // swift-format-ignore: NoPlaygroundLiterals
  /// Tint used for the HP stat.
  public static let hpColor = #colorLiteral(red: 0.974, green: 0.026, blue: 0.0, alpha: 1.0)
  // swift-format-ignore: NoPlaygroundLiterals
  /// Tint used for the attack stat.
  public static let attackColor = #colorLiteral(red: 0.923, green: 0.501, blue: 0.109, alpha: 1.0)
  // swift-format-ignore: NoPlaygroundLiterals
  /// Tint used for the defense stat.
  public static let defenseColor = #colorLiteral(red: 0.964, green: 0.812, blue: 0.0, alpha: 1.0)
  // swift-format-ignore: NoPlaygroundLiterals
  /// Tint used for the special attack stat.
  public static let specialAttackColor = #colorLiteral(red: 0.418, green: 0.57, blue: 0.956, alpha: 1.0)
  // swift-format-ignore: NoPlaygroundLiterals
  /// Tint used for the special defense stat.
  public static let specialDefenseColor = #colorLiteral(red: 0.497, green: 0.781, blue: 0.27, alpha: 1.0)
  // swift-format-ignore: NoPlaygroundLiterals
  /// Tint used for the speed stat.
  public static let speedColor = #colorLiteral(red: 0.949, green: 0.351, blue: 0.53, alpha: 1.0)
  /// Tint used for the total stat.
  public static let totalColor = UIColor.clear
}
