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
extension StoredItem: CanonicallyNamed { public var canonicalName: String { z_canonicalName ?? _missingString } }

//// MARK: - Identifiable
//extension Item: Identifiable {
//
//    public var id: String { name + game.title }
//
//}

// MARK: - Values
extension StoredItem {
  public var bulbapediaURL: URL {
    get { URL(string: z_bulbapediaURL!)! }
    set { z_bulbapediaURL = newValue.absoluteString }
  }
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set { z_game = newValue.rawValue }
  }
  public var generationIntroduced: Generation {
    get { Generation(rawValue: Int(z_generationIntroduced))! }
    set { z_generationIntroduced = Int16(newValue.rawValue) }
  }
  public var imageName: String {
    get { z_imageName! }
    set { z_imageName = newValue }
  }
  public var itemDescription: String {
    get { z_itemDescription! }
    set { z_itemDescription = newValue }
  }
  public var itemType: ItemType {
    get { ItemType(rawValue: Int(z_itemType))! }
    set { z_itemType = Int16(newValue.rawValue) }
  }
  public var name: String {
    get { z_name! }
    set {
      z_name = newValue
      z_canonicalName = newValue.normalizedForSearch
    }
  }
  public var pokemonDBURL: URL? {
    get {
      guard let z_pokemonDBURL else { return nil }
      return URL(string: z_pokemonDBURL)
    }
    set { z_pokemonDBURL = newValue?.absoluteString }
  }
}
