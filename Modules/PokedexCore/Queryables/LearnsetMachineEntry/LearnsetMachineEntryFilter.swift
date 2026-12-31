//
//  LearnsetMachineEntryFilter.swift
//
//
//  Created by Daniel Byon on 10/3/22.
//

import CoreData
import Foundation

/// Fetch criteria for learnset machine entry records.
public struct LearnsetMachineEntryFilter: QueryFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredLearnsetEntry

  /// Initial filter used when the caller supplies none.
  public static var `default`: LearnsetMachineEntryFilter {
    .init(
      predicate: NSPredicate.init(value: false),
      sortDescriptors: [
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_machine.z_type), ascending: true),
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_machine.z_number), ascending: true),
      ],
    )
  }

  private let predicate: NSPredicate
  private let sortDescriptors: [NSSortDescriptor]

  /// Finds machines compatible with this form.
  public init(pokemonForm: PokemonDetailForm) {
    self.init(
      predicate: NSPredicate(
        format:
          "\(#keyPath(StoredLearnsetEntry.z_form.z_pokemon.z_index)) == %d && \(#keyPath(StoredLearnsetEntry.z_form.z_formIndex)) == %d",
        pokemonForm.index,
        pokemonForm.formIndex,
      ),
      sortDescriptors: [
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_machine.z_type), ascending: true),
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_machine.z_number), ascending: true),
      ],
    )
  }

  /// Finds forms that can learn this move by machine.
  public init(move: Move) {
    self.init(
      predicate: NSPredicate(
        format:
          "\(#keyPath(StoredLearnsetEntry.z_machine.z_move.z_index)) == %d && \(#keyPath(StoredLearnsetEntry.z_form.z_game)) == %@",
        move.index,
        move.game.rawValue,
      ),
      sortDescriptors: [
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_form.z_index), ascending: true),
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_form.z_formIndex), ascending: true),
        NSSortDescriptor(key: #keyPath(StoredLearnsetEntry.z_machine.z_number), ascending: true),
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
      #keyPath(StoredLearnsetEntry.z_machine), #keyPath(StoredLearnsetEntry.z_machine.z_move),
      #keyPath(StoredLearnsetEntry.z_form), #keyPath(StoredLearnsetEntry.z_form.z_pokemon),
    ]
    return fetchRequest
  }
}
