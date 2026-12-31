//
//  StoredPokemon+Extension.swift
//  Database
//
//  Created by Daniel Byon on 12/18/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Fetch Requests
extension StoredPokemon {
  public static func allFetchRequest(for game: Game, filter: Filter) -> NSFetchRequest<StoredPokemon> {
    let request: NSFetchRequest<StoredPokemon> = StoredPokemon.fetchRequest()
    request.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: [
      NSPredicate(format: "\(#keyPath(StoredPokemon.i_gameIndex)) == %d", game.databaseIndex), filter.predicate,
    ])
    request.relationshipKeyPathsForPrefetching = [
      #keyPath(StoredPokemon.z_pokedexNumbers), #keyPath(StoredPokemon.z_forms),
    ]
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = filter.sortDescriptors
    return request
  }

  public static func fetchRequest(forName name: String, game: Game) -> NSFetchRequest<StoredPokemon> {
    let request: NSFetchRequest<StoredPokemon> = StoredPokemon.fetchRequest()
    request.fetchLimit = 1
    request.predicate = NSPredicate(
      format: "\(#keyPath(StoredPokemon.z_name)) LIKE[cd] %@ AND \(#keyPath(StoredPokemon.i_gameIndex)) == %d",
      name,
      game.databaseIndex,
    )
    request.relationshipKeyPathsForPrefetching = [
      #keyPath(StoredPokemon.z_pokedexNumbers), #keyPath(StoredPokemon.z_forms),
    ]
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredPokemon.z_index), ascending: true)]
    return request
  }

  public static func fetchRequest(forType type: PokemonType, game: Game) -> NSFetchRequest<StoredPokemon> {
    let request: NSFetchRequest<StoredPokemon> = StoredPokemon.fetchRequest()
    request.predicate = NSPredicate(
      format:
        "\(#keyPath(StoredPokemon.i_gameIndex)) == %d AND (ANY \(#keyPath(StoredPokemon.z_forms.z_primaryType)) == %@ OR ANY \(#keyPath(StoredPokemon.z_forms.z_secondaryType)) == %@)",
      game.databaseIndex,
      type.rawValue,
      type.rawValue,
    )
    request.relationshipKeyPathsForPrefetching = [
      #keyPath(StoredPokemon.z_pokedexNumbers), #keyPath(StoredPokemon.z_forms),
    ]
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredPokemon.z_index), ascending: true)]
    return request
  }

  public static func fetchRequest(for pokemon: StoredPokemon, game: Game) -> NSFetchRequest<StoredPokemon> {
    let request: NSFetchRequest<StoredPokemon> = StoredPokemon.fetchRequest()
    request.fetchLimit = 1
    request.predicate = NSPredicate(
      format: "self == %@ AND \(#keyPath(StoredPokemon.i_gameIndex)) == %d",
      pokemon.objectID,
      game.databaseIndex,
    )
    request.returnsObjectsAsFaults = false
    request.relationshipKeyPathsForPrefetching = [
      #keyPath(StoredPokemon.z_pokedexNumbers), #keyPath(StoredPokemon.z_forms),
      #keyPath(StoredPokemon.z_forms.z_baseStats), #keyPath(StoredPokemon.z_forms.z_evolutions),
      #keyPath(StoredPokemon.z_forms.z_evolutions.ability), #keyPath(StoredPokemon.z_forms.z_evolutions.item),
      #keyPath(StoredPokemon.z_forms.z_evolutions.move), #keyPath(StoredPokemon.z_forms.z_evolutions.pokemon),
      #keyPath(StoredPokemon.z_forms.z_evYield), #keyPath(StoredPokemon.z_forms.z_hiddenAbility),
      #keyPath(StoredPokemon.z_forms.z_primaryAbility), #keyPath(StoredPokemon.z_forms.z_secondaryAbility),
      #keyPath(StoredPokemon.z_locationPokemons), "z_locationPokemons.z_location",
    ]
    request.sortDescriptors = [NSSortDescriptor(key: #keyPath(StoredPokemon.z_index), ascending: true)]
    return request
  }
}

// MARK: - CanonicallyNamed
extension StoredPokemon: CanonicallyNamed { public var canonicalName: String { z_canonicalName ?? _missingString } }

//// MARK: - Identifiable
//extension Pokemon: Identifiable {
//
//    public var id: Int { index }
//
//}

// MARK: - Computed Properties
extension StoredPokemon { public var femaleRatio: Double? { maleRatio != nil ? 100.0 - maleRatio! : nil } }

// MARK: - Values
extension StoredPokemon {
  public var bulbapediaURL: URL {
    get { URL(string: z_bulbapediaURL!)! }
    set { z_bulbapediaURL = newValue.absoluteString }
  }
  public var catchRate: Int {
    get { Int(z_catchRate) }
    set { z_catchRate = Int16(newValue) }
  }
  public var eggGroups: [EggGroup] {
    get { (z_eggGroups ?? _missingString).components(separatedBy: ",").compactMap { EggGroup(rawValue: $0) } }
    set { z_eggGroups = newValue.map { $0.rawValue }.joined(separator: ",") }
  }
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set {
      z_game = newValue.rawValue
      i_gameIndex = Int16(newValue.databaseIndex)
    }
  }
  public var generationIntroduced: Generation {
    get { Generation(rawValue: Int(z_generationIntroduced))! }
    set { z_generationIntroduced = Int16(newValue.rawValue) }
  }
  public var index: Int {
    get { Int(z_index) }
    set { z_index = Int16(newValue) }
  }
  public var levelingRate: LevelingRate {
    get { LevelingRate(rawValue: z_levelingRate!)! }
    set { z_levelingRate = newValue.rawValue }
  }
  public var maleRatio: Double? {
    get { z_maleRatio?.doubleValue }
    set { z_maleRatio = newValue != nil ? NSNumber(value: newValue!) : nil }
  }
  public var name: String {
    get { z_name! }
    set {
      z_name = newValue
      z_canonicalName = newValue.normalizedForSearch
    }
  }
  public var primaryType: PokemonType {
    get { PokemonType(rawValue: z_overallPrimaryType!)! }
    set { z_overallPrimaryType = newValue.rawValue }
  }
  public var pokemonDBURL: URL {
    get { URL(string: z_pokemonDBURL!)! }
    set { z_pokemonDBURL = newValue.absoluteString }
  }
  public var secondaryType: PokemonType? {
    get {
      guard let z_overallSecondaryType else { return nil }
      return PokemonType(rawValue: z_overallSecondaryType)
    }
    set { z_overallSecondaryType = newValue?.rawValue }
  }
  public var spriteName: String {
    get { z_spriteName! }
    set { z_spriteName = newValue }
  }

  public var forms: [StoredPokemonForm] {
    get { ((z_forms?.allObjects ?? []) as! [StoredPokemonForm]).sorted { $0.formIndex < $1.formIndex } }
    set {
      z_forms = NSSet(array: newValue)
      z_formCount = Int16(newValue.count)
    }
  }
  public var pokedexNumbers: StoredPokedexNumbers {
    get { z_pokedexNumbers! }
    set { z_pokedexNumbers = newValue }
  }
}

extension StoredPokemon {
  public var defaultForm: StoredPokemonForm { forms.first! }

  public var hasAlternateForms: Bool { z_formCount > 1 }
}

extension StoredPokemon.Filter {
  fileprivate var predicate: NSPredicate { NSPredicate(format: "\(filterBy.keyPath) != -1") }

  fileprivate var sortDescriptors: [NSSortDescriptor] {
    let ascending = sortOrder == .ascending
    switch sortBy {
    case .number: return [NSSortDescriptor(key: filterBy.keyPath, ascending: ascending)]
    case .name: return [NSSortDescriptor(key: #keyPath(StoredPokemon.z_name), ascending: ascending)]
    }
  }
}
