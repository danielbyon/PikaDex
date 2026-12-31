//
//  StoredItem+Extension.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/26/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Fetch Requests
extension StoredItem {
  /// Requests all items for the selected game.
  public static func allFetchRequest(for game: Game) -> NSFetchRequest<StoredItem> {
    let request: NSFetchRequest<StoredItem> = StoredItem.fetchRequest()
    request.predicate = NSPredicate(format: "\(#keyPath(StoredItem.i_gameIndex)) == %d", game.databaseIndex)
    request.sortDescriptors = [
      NSSortDescriptor(key: #keyPath(StoredItem.i_nameIndex), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredItem.z_generationIntroduced), ascending: true),
    ]
    commonConfigureRequest(request)
    return request
  }

  /// Requests one item matching the name pattern across all games.
  public static func fetchRequest(forName name: String, game: Game) -> NSFetchRequest<StoredItem> {
    let request: NSFetchRequest<StoredItem> = StoredItem.fetchRequest()
    request.fetchLimit = 1
    request.predicate = NSPredicate(format: "\(#keyPath(StoredItem.z_name)) LIKE[cd] %@", name)
    request.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredItem.i_nameIndex), ascending: true)]
    commonConfigureRequest(request)
    return request
  }

  private static func commonConfigureRequest(_ request: NSFetchRequest<StoredItem>) {
    request.relationshipKeyPathsForPrefetching = [#keyPath(StoredItem.bagInfo), #keyPath(StoredItem.berryInfo)]
    request.returnsObjectsAsFaults = false
  }
}

// MARK: - CanonicallyNamed
extension StoredItem: CanonicallyNamed {
  /// Normalized name used for catalog searches.
  public var canonicalName: String { z_canonicalName ?? _missingString }
}

//// MARK: - Identifiable
//extension Item: Identifiable {
//
//    public var id: String { name + game.title }
//
//}

// MARK: - Values
extension StoredItem {
  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Link to the corresponding Bulbapedia article.
  public var bulbapediaURL: URL {
    get { URL(string: z_bulbapediaURL!)! }
    set { z_bulbapediaURL = newValue.absoluteString }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Game or aggregate dataset this entry belongs to.
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set { z_game = newValue.rawValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// First generation in which this entry appears.
  public var generationIntroduced: Generation {
    get { Generation(rawValue: Int(z_generationIntroduced))! }
    set { z_generationIntroduced = Int16(newValue.rawValue) }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Asset name for the full image.
  public var imageName: String {
    get { z_imageName! }
    set { z_imageName = newValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Text shown for the item in this dataset.
  public var itemDescription: String {
    get { z_itemDescription! }
    set { z_itemDescription = newValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Category used to select the item's detail record.
  public var itemType: ItemType {
    get { ItemType(rawValue: Int(z_itemType))! }
    set { z_itemType = Int16(newValue.rawValue) }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Name used to identify this item.
  public var name: String {
    get { z_name! }
    set {
      z_name = newValue
      z_canonicalName = newValue.normalizedForSearch
    }
  }
  /// Link to the corresponding Pokémon Database entry.
  public var pokemonDBURL: URL? {
    get {
      guard let storedPokemonDBURL = z_pokemonDBURL else { return nil }
      return URL(string: storedPokemonDBURL)
    }
    set { z_pokemonDBURL = newValue?.absoluteString }
  }
}
