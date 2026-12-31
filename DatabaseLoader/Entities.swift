//
//  Entities.swift
//  DatabaseLoader
//
//  Created by Daniel Byon on 4/26/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import DatabasePipelineSupport
import Foundation
import PokedexCore

struct BulbapediaItem: Decodable {
  struct Price: Decodable {
    private enum CodingKeys: String, CodingKey {
      case rawCost = "cost"
      case rawSell = "sell"
    }

    private let rawCost: String
    private let rawSell: String

    var cost: Int? { Int(rawCost) }
    var sell: Int? { Int(rawSell) }

    init(cost: String, sell: String) {
      self.rawCost = cost
      self.rawSell = sell
    }
  }

  struct ItemInfo {
    let pocket: Pocket?
    let price: Price?
  }

  let bulbapediaURL: URL
  let descriptions: [String: String]
  let generationIntroduced: String
  let imageName: String
  let name: String
  let pocket: [String: Pocket]
  let prices: [String: Price]?

  var generation: Generation {
    switch generationIntroduced {
    case "I": return .i
    case "II": return .ii
    case "III": return .iii
    case "IV": return .iv
    case "V": return .v
    case "VI": return .vi
    case "VII": return .vii
    case "VIII": return .viii
    case "IX": return .ix
    default: fatalError()
    }
  }

  func itemInfo(for game: Game) -> ItemInfo {
    let pocket = pocket(for: game)
    let price = prices?[game.rawValue]
    return ItemInfo(pocket: pocket, price: price)
  }

  func pocket(for game: Game) -> Pocket? {
    if let pocket = pocket[game.rawValue] {
      return pocket
    } else if let generation = game.metadata?.generation, let pocket = pocket[generation.dictValue] {
      return pocket
    } else {
      return nil
    }
  }
}

struct BulbapediaBerry: Decodable {
  let index: String
  let name: String
  private let game: String
  private let generation: String
  private let sizeInCm: String?
  private let firmness: String?
  let description: String
  private let spicy: String?
  private let dry: String?
  private let sweet: String?
  private let bitter: String?
  private let sour: String?

  // The legacy loader treats invalid source fields and missing references as fatal.
  // swift-format-ignore: NeverForceUnwrap
  var berryGame: Game { Game(rawValue: game)! }
  // swift-format-ignore: NeverForceUnwrap
  var generationIntroduced: Generation { Generation(rawValue: Int(generation)!)! }
  // swift-format-ignore: NeverForceUnwrap
  var size: Double { sizeInCm != nil ? Double(sizeInCm!)! : -1 }
  // swift-format-ignore: NeverForceUnwrap
  var berryFirmness: BerryFirmness { BerryFirmness(rawValue: firmness!)! }
  // swift-format-ignore: NeverForceUnwrap
  var berrySpicy: Int16? { spicy != nil ? Int16(spicy!)! : nil }
  // swift-format-ignore: NeverForceUnwrap
  var berryDry: Int16? { dry != nil ? Int16(dry!)! : nil }
  // swift-format-ignore: NeverForceUnwrap
  var berrySweet: Int16? { sweet != nil ? Int16(sweet!)! : nil }
  // swift-format-ignore: NeverForceUnwrap
  var berryBitter: Int16? { bitter != nil ? Int16(bitter!)! : nil }
  // swift-format-ignore: NeverForceUnwrap
  var berrySour: Int16? { sour != nil ? Int16(sour!)! : nil }
}
