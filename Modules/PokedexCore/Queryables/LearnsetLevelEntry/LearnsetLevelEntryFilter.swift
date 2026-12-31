//
//  LearnsetLevelEntryFilter.swift
//
//
//  Created by Daniel Byon on 10/3/22.
//

import CoreData
import Foundation

/// Fetch criteria for learnset level entry records.
public struct LearnsetLevelEntryFilter: QueryFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredLearnsetEntry

  /// Initial filter used when the caller supplies none.
  public static var `default`: LearnsetLevelEntryFilter {
    .init(
      predicate: NSPredicate.init(value: false),
      sortDescriptors: [NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_move.z_name), ascending: true)],
    )
  }

  private let predicate: NSPredicate
  private let sortDescriptors: [NSSortDescriptor]

  /// Finds moves this form learns up to the optional level limit.
  public init(pokemonForm: PokemonDetailForm, maxLevel: Int? = nil) {
    let predicate: NSPredicate
    if let maxLevel {
      predicate = NSPredicate(
        format:
          "\(#keyPath(StoredLearnsetEntry.z_form.z_pokemon.z_index)) == %d && \(#keyPath(StoredLearnsetEntry.z_form.z_formIndex)) == %d && \(#keyPath(StoredLearnsetEntry.z_level)) <= %d",
        pokemonForm.index,
        pokemonForm.formIndex,
        maxLevel,
      )
    } else {
      predicate = NSPredicate(
        format:
          "\(#keyPath(StoredLearnsetEntry.z_form.z_pokemon.z_index)) == %d && \(#keyPath(StoredLearnsetEntry.z_form.z_formIndex)) == %d",
        pokemonForm.index,
        pokemonForm.formIndex,
      )
    }
    self.init(
      predicate: predicate,
      sortDescriptors: [
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_level), ascending: true),
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_move.z_name), ascending: true),
      ],
    )
  }

  /// Finds forms that learn this move by leveling up.
  public init(move: Move) {
    self.init(
      predicate: NSPredicate(
        format:
          "\(#keyPath(StoredLearnsetEntry.z_move.z_index)) == %d AND \(#keyPath(StoredLearnsetEntry.z_form.z_game)) == %@",
        move.index,
        move.game.rawValue,
      ),
      sortDescriptors: [
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_form.z_index), ascending: true),
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_form.z_formIndex), ascending: true),
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_level), ascending: true),
      ],
    )
  }

  init(predicate: NSPredicate, sortDescriptors: [NSSortDescriptor]) {
    self.predicate = predicate
    self.sortDescriptors = sortDescriptors
  }

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() -> NSFetchRequest<StoredLearnsetEntry> {
    let fetchRequest: NSFetchRequest<StoredLearnsetEntry> = StoredLearnsetEntry.fetchRequest()
    fetchRequest.predicate = predicate
    fetchRequest.sortDescriptors = sortDescriptors
    fetchRequest.relationshipKeyPathsForPrefetching = [
      #keyPath(StoredLearnsetEntry.z_move), #keyPath(StoredLearnsetEntry.z_form),
      #keyPath(StoredLearnsetEntry.z_form.z_pokemon),
    ]
    return fetchRequest
  }
}
