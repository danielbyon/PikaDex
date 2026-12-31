//
//  PokepediaProduct.swift
//  Pokedex
//
//  Created by Daniel Byon on 5/11/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

enum PokepediaProduct: String, CaseIterable {
  case all3DSGames = "com.danielbyon.pokepedia.iap.all3dsgames"
  case allDSGames = "com.danielbyon.pokepedia.iap.alldsgames"
  case allGameBoyGames = "com.danielbyon.pokepedia.iap.allgameboygames"
  case allSwitchGames = "com.danielbyon.pokepedia.iap.allswitchgames"
  case allGames = "com.danielbyon.pokepedia.iap.allgames"
  case generation1 = "com.danielbyon.pokepedia.iap.generation1"
  case generation2 = "com.danielbyon.pokepedia.iap.generation2"
  case rubySapphireEmerald = "com.danielbyon.pokepedia.iap.rubysapphireemerald"
  case fireRedLeafGreen = "com.danielbyon.pokepedia.iap.fireredleafgreen"
  case diamondPearlPlatinum = "com.danielbyon.pokepedia.iap.diamondpearlplatinum"
  case heartGoldSoulSilver = "com.danielbyon.pokepedia.iap.heartgoldsoulsilver"
  case blackWhite = "com.danielbyon.pokepedia.iap.blackwhite"
  case black2White2 = "com.danielbyon.pokepedia.iap.black2white2"
  case xY = "com.danielbyon.pokepedia.iap.xy"
  case omegaRubyAlphaSapphire = "com.danielbyon.pokepedia.iap.omegarubyalphasapphire"
  case sunMoon = "com.danielbyon.pokepedia.iap.sunmoon"
  case ultraSunUltraMoon = "com.danielbyon.pokepedia.iap.ultrasunultramoon"
  case letsGoPikachuLetsGoEevee = "com.danielbyon.pokepedia.iap.letsgopikachuletsgoeevee"
  case swordShield = "com.danielbyon.pokepedia.iap.swordshield"
  case smallTip = "com.danielbyon.pokepedia.iap.tipjarsmall"
  case mediumTip = "com.danielbyon.pokepedia.iap.tipjarmedium"
  case largeTip = "com.danielbyon.pokepedia.iap.tipjarlarge"
}

// MARK: - StoreKit
extension PokepediaProduct {
  var productIdentifier: ProductIdentifier { rawValue }

  var isTip: Bool {
    switch self {
    case .smallTip, .mediumTip, .largeTip: return true
    default: return false
    }
  }

  static let allProducts: Set<ProductIdentifier> = Set(PokepediaProduct.allCases.map { $0.productIdentifier })

  static let allConsoleProductsInOrder: [PokepediaProduct] = [
    .allGames, .allSwitchGames, .all3DSGames, .allDSGames, .allGameBoyGames,
  ]

  static let allTipProductsInOrder: [PokepediaProduct] = [.smallTip, .mediumTip, .largeTip]

  /// Discount values for applicable product identifiers, in percent.
  static let allBundleDiscounts: [String: Int] = [
    Self.allGames.productIdentifier: 64, Self.all3DSGames.productIdentifier: 50, Self.allDSGames.productIdentifier: 50,
    Self.allGameBoyGames.productIdentifier: 50,
  ]

  static let allBundleProducts: [PokepediaProduct: Set<PokepediaProduct>] = [
    .allGames: allGameProducts, .allSwitchGames: allSwitchProducts, .all3DSGames: allNintendo3DSProducts,
    .allDSGames: allNintendoDSProducts, .allGameBoyGames: allGameBoyProducts,
  ]

  static let allSwitchProducts: Set<PokepediaProduct> = [.letsGoPikachuLetsGoEevee, .swordShield]

  static let allNintendo3DSProducts: Set<PokepediaProduct> = [
    .xY, .omegaRubyAlphaSapphire, .sunMoon, .ultraSunUltraMoon,
  ]

  static let allNintendoDSProducts: Set<PokepediaProduct> = [
    .diamondPearlPlatinum, .heartGoldSoulSilver, .blackWhite, .black2White2,
  ]

  static let allGameBoyProducts: Set<PokepediaProduct> = [
    .generation1, .generation2, .rubySapphireEmerald, .fireRedLeafGreen,
  ]

  static let allGameProducts: Set<PokepediaProduct> = [
    .generation1, .generation2, .rubySapphireEmerald, .fireRedLeafGreen, .diamondPearlPlatinum, .heartGoldSoulSilver,
    .blackWhite, .black2White2, .xY, .omegaRubyAlphaSapphire, .sunMoon, .ultraSunUltraMoon, .letsGoPikachuLetsGoEevee,
    .swordShield,
  ]
}

// MARK: - Purchase State
extension PokepediaProduct {
  var bitwiseValue: Int64 {
    var value: Int64 = 0
    switch self {
    case .all3DSGames:
      for game in [Game.x, .y, .omegaRuby, .alphaSapphire, .sun, .moon, .ultraSun, .ultraMoon] {
        value |= game.bitwiseValue
      }
    case .allDSGames:
      for game in [Game.diamond, .pearl, .platinum, .heartGold, .soulSilver, .black, .white, .black2, .white2] {
        value |= game.bitwiseValue
      }
    case .allGameBoyGames:
      for game in [
        Game.red, .blue, .yellow, .gold, .silver, .crystal, .ruby, .sapphire, .emerald, .fireRed, .leafGreen,
      ] { value |= game.bitwiseValue }
    case .allSwitchGames:
      for game in [
        Game.letsGoPikachu, .letsGoEevee, .sword, .shield, .brilliantDiamond, .shiningPearl, .legendsArceus, .scarlet,
        .violet,
      ] { value |= game.bitwiseValue }
    case .allGames: for game in Game.allDatasets { value |= game.bitwiseValue }
    case .generation1: for game in Generation.i.games { value |= game.bitwiseValue }
    case .generation2: for game in Generation.ii.games { value |= game.bitwiseValue }
    case .rubySapphireEmerald: for game in [Game.ruby, .sapphire, .emerald] { value |= game.bitwiseValue }
    case .fireRedLeafGreen: for game in [Game.fireRed, .leafGreen] { value |= game.bitwiseValue }
    case .diamondPearlPlatinum: for game in [Game.diamond, .pearl, .platinum] { value |= game.bitwiseValue }
    case .heartGoldSoulSilver: for game in [Game.heartGold, .soulSilver] { value |= game.bitwiseValue }
    case .blackWhite: for game in [Game.black, .white] { value |= game.bitwiseValue }
    case .black2White2: for game in [Game.black2, .white2] { value |= game.bitwiseValue }
    case .xY: for game in [Game.x, .y] { value |= game.bitwiseValue }
    case .omegaRubyAlphaSapphire: for game in [Game.omegaRuby, .alphaSapphire] { value |= game.bitwiseValue }
    case .sunMoon: for game in [Game.sun, .moon] { value |= game.bitwiseValue }
    case .ultraSunUltraMoon: for game in [Game.ultraSun, .ultraMoon] { value |= game.bitwiseValue }
    case .letsGoPikachuLetsGoEevee: for game in [Game.letsGoPikachu, .letsGoEevee] { value |= game.bitwiseValue }
    case .swordShield: for game in [Game.sword, .shield] { value |= game.bitwiseValue }
    case .smallTip, .mediumTip, .largeTip: break
    }
    return value
  }

  static var defaultPurchaseValue: Int64 { 0 }
}
