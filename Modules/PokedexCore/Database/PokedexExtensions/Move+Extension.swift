//
//  StoredMove+CoreData.swift
//  Database
//
//  Created by Daniel Byon on 12/22/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Fetch Requests
extension StoredMove {
  /// Requests all moves for the selected game.
  public static func allFetchRequest(for game: Game) -> NSFetchRequest<StoredMove> {
    let predicate = allMovesPredicate(for: game)
    return makeFetchRequest(with: predicate, game: game)
  }

  /// Restricts a move fetch to the requested game.
  public static func allMovesPredicate(for game: Game) -> NSPredicate {
    return NSPredicate(format: "\(#keyPath(StoredMove.z_game)) == %@", game.rawValue)
  }

  /// Matches moves in the requested game against the search text.
  public static func allMovesSearchPredicate(for game: Game, searchText: String) -> NSPredicate {
    return NSPredicate(
      format: "\(#keyPath(StoredMove.z_game)) == %@ AND \(#keyPath(StoredMove.z_canonicalName)) CONTAINS[cd] %@",
      game.rawValue,
      searchText,
    )
  }

  /// Finds moves of a given type in the selected game.
  public static func fetchRequest(forType type: PokemonType, game: Game) -> NSFetchRequest<StoredMove> {
    let predicate = NSPredicate(
      format: "\(#keyPath(StoredMove.z_game)) == %@ AND z_type == %@",
      game.rawValue,
      type.rawValue,
    )
    return makeFetchRequest(with: predicate, game: game)
  }

  /// Finds a move by name in the selected game.
  public static func fetchRequest(withName name: String, game: Game) -> NSFetchRequest<StoredMove> {
    let predicate = NSPredicate(
      format: "\(#keyPath(StoredMove.z_game)) == %@ AND \(#keyPath(StoredMove.z_name)) == %@",
      game.rawValue,
      name,
    )
    let request = makeFetchRequest(with: predicate, game: game)
    request.fetchLimit = 1
    return request
  }

  private static func makeFetchRequest(with predicate: NSPredicate, game: Game) -> NSFetchRequest<StoredMove> {
    let request: NSFetchRequest<StoredMove> = StoredMove.fetchRequest()
    request.predicate = predicate
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredMove.z_name), ascending: true)]
    return request
  }
}

// MARK: - CanonicallyNamed
extension StoredMove: CanonicallyNamed {
  /// Normalized name used for catalog searches.
  public var canonicalName: String { z_canonicalName ?? _missingString }
}

//// MARK: - Identifiable
//extension Move: Identifiable {
//
//    public var id: String { name }
//
//}

// MARK: - Properties
extension StoredMove {
  /// Base accuracy recorded for the move.
  public var accuracy: Int? {
    get { (value(forKeyPath: #keyPath(StoredMove.z_accuracy)) as? Int16)?.toInt() }
    set { z_accuracy = newValue?.toInt16() ?? 0 }
  }
  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Link to the corresponding Bulbapedia article.
  public var bulbapediaURL: URL {
    get { URL(string: z_bulbapediaURL!)! }
    set { z_bulbapediaURL = newValue.absoluteString }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Damage class of the move.
  public var category: MoveCategory {
    get { MoveCategory(rawValue: z_category!)! }
    set { z_category = newValue.rawValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Game or aggregate dataset this entry belongs to.
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set {
      z_game = newValue.rawValue
      i_gameIndex = Int16(newValue.databaseIndex)
    }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// First generation in which this entry appears.
  public var generationIntroduced: Generation {
    get { Generation(rawValue: Int(z_generationIntroduced))! }
    set { z_generationIntroduced = Int16(newValue.rawValue) }
  }
  /// Numeric catalog index for this move.
  public var index: Int {
    get { Int(z_index) }
    set { z_index = Int16(newValue) }
  }
  /// Maximum power points after PP upgrades.
  public var maxPP: Int? {
    get { (value(forKeyPath: #keyPath(StoredMove.z_maxPP)) as? Int16)?.toInt() }
    set { z_maxPP = newValue?.toInt16() ?? 0 }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Effect text for the move.
  public var moveDescription: String {
    get { z_moveDescription! }
    set { z_moveDescription = newValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Name used to identify this move.
  public var name: String {
    get { z_name! }
    set {
      z_name = newValue
      z_canonicalName = newValue.normalizedForSearch
    }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Link to the corresponding Pokémon Database entry.
  public var pokemonDBURL: URL {
    get { URL(string: z_pokemonDBURL!)! }
    set { z_pokemonDBURL = newValue.absoluteString }
  }
  /// Base power recorded for the move.
  public var power: Int? {
    get { (value(forKeyPath: #keyPath(StoredMove.z_power)) as? Int16)?.toInt() }
    set { z_power = newValue?.toInt16() ?? 0 }
  }
  /// Initial power points for the move.
  public var pp: Int? {
    get { (value(forKeyPath: #keyPath(StoredMove.z_pp)) as? Int16)?.toInt() }
    set { z_pp = newValue?.toInt16() ?? 0 }
  }
  /// Unused.
  public var priority: Int {
    get { Int(z_priority) }
    set { z_priority = Int16(newValue) }
  }
  /// Targeting flag for ally position 1.
  public var targetAlly1: Bool {
    get { z_targetAlly1 }
    set { z_targetAlly1 = newValue }
  }
  /// Targeting flag for ally position 2.
  public var targetAlly2: Bool {
    get { z_targetAlly2 }
    set { z_targetAlly2 = newValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Description of the move's targeting pattern.
  public var targetDescription: String {
    get { z_targetDescription! }
    set { z_targetDescription = newValue }
  }
  /// Targeting flag for opponent position 1.
  public var targetEnemy1: Bool {
    get { z_targetEnemy1 }
    set { z_targetEnemy1 = newValue }
  }
  /// Targeting flag for opponent position 2.
  public var targetEnemy2: Bool {
    get { z_targetEnemy2 }
    set { z_targetEnemy2 = newValue }
  }
  /// Targeting flag for opponent position 3.
  public var targetEnemy3: Bool {
    get { z_targetEnemy3 }
    set { z_targetEnemy3 = newValue }
  }
  /// Whether the move can target its user.
  public var targetSelf: Bool {
    get { z_targetSelf }
    set { z_targetSelf = newValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Type associated with this move entry.
  public var type: PokemonType {
    get { PokemonType(rawValue: z_type!)! }
    set { z_type = newValue.rawValue }
  }
}
