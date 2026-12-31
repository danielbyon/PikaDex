//
//  Item.swift
//
//
//  Created by Daniel Byon on 10/20/22.
//

import Foundation

/// A game item with bag or berry details.
public struct Item: Queryable {
  /// Filter used when fetching item records.
  public typealias Filter = ItemFilter

  /// Name used to identify this item.
  public let name: String
  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// First generation in which this entry appears.
  public let generationIntroduced: Generation
  /// Kind of item used to select its detail view.
  public let type: ItemType
  /// Text shown for the item in this dataset.
  public let itemDescription: String
  /// Asset name of the menu sprite.
  public let spriteName: String
  /// Details specific to the kind of item.
  public let info: ItemInfo
  /// Link to the corresponding Bulbapedia article.
  public let bulbapediaURL: URL
  /// Link to the corresponding Pokémon Database entry.
  public let pokemonDBURL: URL?

  /// Distinguishes bag information from berry information.
  public enum ItemInfo {
    case bag(BagInfo)
    case berry(BerryInfo)
  }

  /// Bag description, prices and pocket.
  public struct BagInfo {
    /// Text shown for the item in this dataset.
    public let itemDescription: String
    /// Price paid to buy the item.
    public let cost: Int?
    /// Amount received when selling the item.
    public let sell: Int?
    /// Bag compartment where the item belongs.
    public let pocket: Pocket?

    /// Copies the stored record into an item value.
    public init(result: StoredBagItemInfo) {
      self.itemDescription = result.itemDescription
      self.cost = result.cost?.intValue
      self.sell = result.sell?.intValue
      self.pocket = result.pocket
    }

    /// Records the description and any available prices and pocket assignment.
    public init(itemDescription: String, cost: Int? = nil, sell: Int? = nil, pocket: Pocket? = nil) {
      self.itemDescription = itemDescription
      self.cost = cost
      self.sell = sell
      self.pocket = pocket
    }
  }

  /// Berry characteristics and flavor profile.
  public struct BerryInfo {
    /// Text shown for the item in this dataset.
    public let itemDescription: String
    /// Berry size in centimeters.
    public let sizeInCm: Double
    /// Texture of the berry.
    public let firmness: BerryFirmness?
    /// Strength of the berry’s bitter flavor.
    public let bitter: Int
    /// Strength of the berry’s dry flavor.
    public let dry: Int
    /// Strength of the berry’s sour flavor.
    public let sour: Int
    /// Strength of the berry’s spicy flavor.
    public let spicy: Int
    /// Strength of the berry’s sweet flavor.
    public let sweet: Int

    /// Copies the stored record into an item value.
    public init(result: StoredBerryItemInfo) {
      self.itemDescription = result.itemDescription
      self.sizeInCm = result.sizeInCm
      self.firmness = result.firmness
      self.bitter = Int(result.bitter)
      self.dry = Int(result.dry)
      self.sour = Int(result.sour)
      self.spicy = Int(result.spicy)
      self.sweet = Int(result.sweet)
    }

    /// Combines the berry description with its physical and flavor characteristics.
    public init(
      itemDescription: String,
      sizeInCm: Double,
      firmness: BerryFirmness? = nil,
      bitter: Int,
      dry: Int,
      sour: Int,
      spicy: Int,
      sweet: Int,
    ) {
      self.itemDescription = itemDescription
      self.sizeInCm = sizeInCm
      self.firmness = firmness
      self.bitter = bitter
      self.dry = dry
      self.sour = sour
      self.spicy = spicy
      self.sweet = sweet
    }
  }

  /// Copies the stored record into an item value.
  public init(result: StoredItem) {
    self.name = result.name
    self.game = result.game
    self.generationIntroduced = result.generationIntroduced
    self.type = result.itemType
    self.itemDescription = result.itemDescription
    self.spriteName = result.imageName
    // The item kind requires its matching detail record.
    // swift-format-ignore: NeverForceUnwrap
    switch result.itemType {
    case .item: self.info = .bag(.init(result: result.bagInfo!))
    case .berry: self.info = .berry(.init(result: result.berryInfo!))
    }
    self.bulbapediaURL = result.bulbapediaURL
    self.pokemonDBURL = result.pokemonDBURL
  }

  /// Combines an item with its category-specific details and external links.
  public init(
    name: String,
    game: Game,
    generationIntroduced: Generation,
    type: ItemType,
    itemDescription: String,
    spriteName: String,
    info: ItemInfo,
    bulbapediaURL: URL,
    pokemonDBURL: URL?,
  ) {
    self.name = name
    self.game = game
    self.generationIntroduced = generationIntroduced
    self.type = type
    self.itemDescription = itemDescription
    self.spriteName = spriteName
    self.info = info
    self.bulbapediaURL = bulbapediaURL
    self.pokemonDBURL = pokemonDBURL
  }
}

extension Item: Codable {}

extension Item: Hashable {}

extension Item.ItemInfo: Codable {}

extension Item.ItemInfo: Hashable {}

extension Item.BagInfo: Codable {}

extension Item.BagInfo: Hashable {}

extension Item.BerryInfo: Codable {}

extension Item.BerryInfo: Hashable {}
