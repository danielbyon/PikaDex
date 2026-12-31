//
//  Nature.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/23/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// Stat changes and flavor preferences associated with a nature.
public struct Nature: Sendable {
  /// Name used to identify this nature.
  public let name: String
  /// Stat that receives the nature bonus.
  public let increasedStat: StatType?
  /// Stat penalized by this nature.
  public let decreasedStat: StatType?
  /// Flavor favored by this nature.
  public let likedFlavor: Flavor?
  /// Flavor avoided by this nature.
  public let dislikedFlavor: Flavor?
}

extension Nature: Comparable {
  /// Orders natures by name.
  public static func < (lhs: Nature, rhs: Nature) -> Bool { lhs.name < rhs.name }
}

extension Nature: Equatable {
  /// Compares names, stat changes and flavor preferences.
  public static func == (lhs: Nature, rhs: Nature) -> Bool {
    lhs.name == rhs.name && lhs.increasedStat == rhs.increasedStat && lhs.decreasedStat == rhs.decreasedStat
      && lhs.likedFlavor == rhs.likedFlavor && lhs.dislikedFlavor == rhs.dislikedFlavor
  }
}

extension Nature: Hashable {
  /// Hashes the fields used to compare nature values.
  public func hash(into hasher: inout Hasher) {
    hasher.combine(name)
    hasher.combine(increasedStat)
    hasher.combine(decreasedStat)
    hasher.combine(likedFlavor)
    hasher.combine(dislikedFlavor)
  }
}

extension Nature: Identifiable {
  /// Uses `name` to identify this value.
  public var id: String { name }
}

extension Nature {
  /// All natures in alphabetical order.
  public static let all: [Nature] = [
    .adamant, .bashful, .bold, .brave, .calm, .careful, .docile, .gentle, .hardy, .hasty, .impish, .jolly, .lax,
    .lonely, .mild, .modest, .naive, .naughty, .quiet, .quirky, .rash, .relaxed, .sassy, .serious, .timid,
  ]

  /// Finds a nature by name.
  public static subscript(name: String) -> Nature? { all.first { $0.name == name } }

  /// Raises attack and lowers special attack.
  public static let adamant = Nature(
    name: "Adamant",
    increasedStat: .attack,
    decreasedStat: .specialAttack,
    likedFlavor: .spicy,
    dislikedFlavor: .dry,
  )

  /// Neutral nature with no stat modifiers.
  public static let bashful = Nature(
    name: "Bashful",
    increasedStat: nil,
    decreasedStat: nil,
    likedFlavor: nil,
    dislikedFlavor: nil,
  )

  /// Raises defense and lowers attack.
  public static let bold = Nature(
    name: "Bold",
    increasedStat: .defense,
    decreasedStat: .attack,
    likedFlavor: .sour,
    dislikedFlavor: .spicy,
  )

  /// Raises attack and lowers speed.
  public static let brave = Nature(
    name: "Brave",
    increasedStat: .attack,
    decreasedStat: .speed,
    likedFlavor: .spicy,
    dislikedFlavor: .sweet,
  )

  /// Raises special defense and lowers attack.
  public static let calm = Nature(
    name: "Calm",
    increasedStat: .specialDefense,
    decreasedStat: .attack,
    likedFlavor: .bitter,
    dislikedFlavor: .spicy,
  )

  /// Raises special defense and lowers special attack.
  public static let careful = Nature(
    name: "Careful",
    increasedStat: .specialDefense,
    decreasedStat: .specialAttack,
    likedFlavor: .bitter,
    dislikedFlavor: .dry,
  )

  /// Neutral nature with no stat modifiers.
  public static let docile = Nature(
    name: "Docile",
    increasedStat: nil,
    decreasedStat: nil,
    likedFlavor: nil,
    dislikedFlavor: nil,
  )

  /// Raises special defense and lowers defense.
  public static let gentle = Nature(
    name: "Gentle",
    increasedStat: .specialDefense,
    decreasedStat: .defense,
    likedFlavor: .bitter,
    dislikedFlavor: .sour,
  )

  /// Neutral nature with no stat modifiers.
  public static let hardy = Nature(
    name: "Hardy",
    increasedStat: nil,
    decreasedStat: nil,
    likedFlavor: nil,
    dislikedFlavor: nil,
  )

  /// Raises speed and lowers defense.
  public static let hasty = Nature(
    name: "Hasty",
    increasedStat: .speed,
    decreasedStat: .defense,
    likedFlavor: .sweet,
    dislikedFlavor: .sour,
  )

  /// Raises defense and lowers special attack.
  public static let impish = Nature(
    name: "Impish",
    increasedStat: .defense,
    decreasedStat: .specialAttack,
    likedFlavor: .sour,
    dislikedFlavor: .dry,
  )

  /// Raises speed and lowers special attack.
  public static let jolly = Nature(
    name: "Jolly",
    increasedStat: .speed,
    decreasedStat: .specialAttack,
    likedFlavor: .sweet,
    dislikedFlavor: .dry,
  )

  /// Raises defense and lowers special defense.
  public static let lax = Nature(
    name: "Lax",
    increasedStat: .defense,
    decreasedStat: .specialDefense,
    likedFlavor: .sour,
    dislikedFlavor: .bitter,
  )

  /// Raises attack and lowers defense.
  public static let lonely = Nature(
    name: "Lonely",
    increasedStat: .attack,
    decreasedStat: .defense,
    likedFlavor: .spicy,
    dislikedFlavor: .sour,
  )

  /// Raises special attack and lowers defense.
  public static let mild = Nature(
    name: "Mild",
    increasedStat: .specialAttack,
    decreasedStat: .defense,
    likedFlavor: .dry,
    dislikedFlavor: .sour,
  )

  /// Raises special attack and lowers attack.
  public static let modest = Nature(
    name: "Modest",
    increasedStat: .specialAttack,
    decreasedStat: .attack,
    likedFlavor: .dry,
    dislikedFlavor: .spicy,
  )

  /// Raises speed and lowers special defense.
  public static let naive = Nature(
    name: "Naïve",
    increasedStat: .speed,
    decreasedStat: .specialDefense,
    likedFlavor: .sweet,
    dislikedFlavor: .bitter,
  )

  /// Raises attack and lowers special defense.
  public static let naughty = Nature(
    name: "Naughty",
    increasedStat: .attack,
    decreasedStat: .specialDefense,
    likedFlavor: .spicy,
    dislikedFlavor: .bitter,
  )

  /// Raises special attack and lowers speed.
  public static let quiet = Nature(
    name: "Quiet",
    increasedStat: .specialAttack,
    decreasedStat: .speed,
    likedFlavor: .dry,
    dislikedFlavor: .sweet,
  )

  /// Neutral nature with no stat modifiers.
  public static let quirky = Nature(
    name: "Quirky",
    increasedStat: nil,
    decreasedStat: nil,
    likedFlavor: nil,
    dislikedFlavor: nil,
  )

  /// Raises special attack and lowers special defense.
  public static let rash = Nature(
    name: "Rash",
    increasedStat: .specialAttack,
    decreasedStat: .specialDefense,
    likedFlavor: .dry,
    dislikedFlavor: .bitter,
  )

  /// Raises defense and lowers speed.
  public static let relaxed = Nature(
    name: "Relaxed",
    increasedStat: .defense,
    decreasedStat: .speed,
    likedFlavor: .sour,
    dislikedFlavor: .sweet,
  )

  /// Raises special defense and lowers speed.
  public static let sassy = Nature(
    name: "Sassy",
    increasedStat: .specialDefense,
    decreasedStat: .speed,
    likedFlavor: .bitter,
    dislikedFlavor: .sweet,
  )

  /// Neutral nature with no stat modifiers.
  public static let serious = Nature(
    name: "Serious",
    increasedStat: nil,
    decreasedStat: nil,
    likedFlavor: nil,
    dislikedFlavor: nil,
  )

  /// Raises speed and lowers attack.
  public static let timid = Nature(
    name: "Timid",
    increasedStat: .speed,
    decreasedStat: .attack,
    likedFlavor: .sweet,
    dislikedFlavor: .spicy,
  )
}
