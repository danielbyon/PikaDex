//
//  StoredLocationPokemon+Extensions.swift
//  Pokedex
//
//  Created by Daniel Byon on 3/11/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import CoreData
import Foundation

// MARK: - Fetch Requests
extension StoredLocationPokemon {
  /// Requests encounters at the selected location in this game.
  public static func fetchRequest(for location: StoredLocation, game: Game) -> NSFetchRequest<StoredLocationPokemon> {
    let request: NSFetchRequest<StoredLocationPokemon> = StoredLocationPokemon.fetchRequest()
    request.predicate = NSPredicate(
      format: "\(#keyPath(StoredLocationPokemon.z_location)) == %@ && \(#keyPath(StoredLocationPokemon.z_game)) == %@",
      location,
      game.rawValue,
    )
    request.relationshipKeyPathsForPrefetching = [
      #keyPath(StoredLocationPokemon.z_location), #keyPath(StoredLocationPokemon.z_pokemon),
      #keyPath(StoredLocationPokemon.z_pokemon.z_forms),
    ]
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [
      NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_area), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_captureMethod), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_pokemon.z_name), ascending: true),
    ]
    return request
  }

  /// Requests encounters for the selected Pokémon in this game.
  public static func fetchRequest(for pokemon: StoredPokemon, game: Game) -> NSFetchRequest<StoredLocationPokemon> {
    let request: NSFetchRequest<StoredLocationPokemon> = StoredLocationPokemon.fetchRequest()
    request.predicate = NSPredicate(
      format: "\(#keyPath(StoredLocationPokemon.z_pokemon)) == %@ && \(#keyPath(StoredLocationPokemon.z_game)) == %@",
      pokemon,
      game.rawValue,
    )
    request.relationshipKeyPathsForPrefetching = [#keyPath(StoredLocationPokemon.z_location)]
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [
      NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_location.z_name), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_area), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_captureMethod), ascending: true),
    ]
    return request
  }
}

//// MARK: - Identifiable
//extension StoredLocationPokemon: Identifiable {
//
//    public var id: String {
//        pokemon.name
//            + area
//            + captureMethod.rawValue
//            + String(describing: z_encounterRateType)
//            + String(describing: z_encounterRate)
//            + String(levelLow)
//            + String(describing: levelHigh)
//            + encounterCondition
//            + (timeOfDay ?? []).map { $0.rawValue }.joined()
//    }
//
//}

// MARK: - Properties
extension StoredLocationPokemon {
  // These accessors expect populated records and trap on missing or invalid data.
  // swift-format-ignore: NeverForceUnwrap
  /// Part of the location where the encounter occurs.
  public var area: String {
    get { z_area! }
    set { z_area = newValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// How the player encounters this Pokémon.
  public var captureMethod: CaptureMethod {
    get { CaptureMethod(rawValue: z_captureMethod!)! }
    set { z_captureMethod = newValue.rawValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Requirement for this encounter to occur.
  public var encounterCondition: String {
    get { z_encounterCondition! }
    set { z_encounterCondition = newValue }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Game or aggregate dataset this entry belongs to.
  public var game: Game {
    get { Game(rawValue: z_game!)! }
    set { z_game = newValue.rawValue }
  }

  /// Upper bound of the encounter level range.
  public var levelHigh: Int? {
    get { (value(forKeyPath: #keyPath(StoredLocationPokemon.z_levelHigh)) as? Int16)?.toInt() }
    set { setValue(newValue, forKeyPath: #keyPath(StoredLocationPokemon.z_levelHigh)) }
  }

  /// Minimum encounter level, or the negated star count for a raid.
  public var levelLow: Int {
    get { Int(z_levelLow) }
    set { z_levelLow = Int16(newValue) }
  }

  // swift-format-ignore: NeverForceUnwrap
  /// Frequency of this encounter.
  public var encounterRate: EncounterRate {
    get { EncounterRate(rateType: EncounterRateType(rawValue: z_encounterRateType!)!, rate: z_encounterRate!) }
    set {
      switch newValue {
      case .percent(let rarity):
        z_encounterRateType = EncounterRateType.percent.rawValue
        z_encounterRate = "\(rarity)"
      case .rarity(let rarity):
        z_encounterRateType = EncounterRateType.rarity.rawValue
        z_encounterRate = rarity.rawValue
      case .unknown:
        z_encounterRateType = EncounterRateType.unknown.rawValue
        z_encounterRate = ""
      }
    }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Location associated with this record.
  public var location: StoredLocation {
    get { z_location! }
    set { z_location = newValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Pokémon associated with this record.
  public var pokemon: StoredPokemon {
    get { z_pokemon! }
    set { z_pokemon = newValue }
  }
  // swift-format-ignore: NeverForceUnwrap
  /// Time restriction on this encounter.
  public var timeOfDay: [TimeOfDay]? {
    get { z_timeOfDay?.components(separatedBy: ",").map { TimeOfDay(rawValue: $0)! } }
    set { z_timeOfDay = newValue?.map { $0.rawValue }.joined(separator: ",") }
  }
}
