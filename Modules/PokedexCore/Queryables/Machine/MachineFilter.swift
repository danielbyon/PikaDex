//
//  MachineFilter.swift
//
//
//  Created by Daniel Byon on 10/21/22.
//

import CoreData
import Foundation

/// Fetch criteria for machine records.
public struct MachineFilter: QueryFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredMachine

  /// Initial filter used when the caller supplies none.
  public static var `default`: MachineFilter { .init(game: .sword) }

  let game: Game

  /// Lists machines in the selected game.
  public init(game: Game) { self.game = game }

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() -> NSFetchRequest<StoredMachine> {
    let request: NSFetchRequest<StoredMachine> = StoredMachine.fetchRequest()
    request.predicate = NSPredicate(format: "\(#keyPath(StoredMachine.i_gameIndex)) == %d", game.databaseIndex)
    request.relationshipKeyPathsForPrefetching = [#keyPath(StoredMachine.z_move)]
    request.returnsObjectsAsFaults = false
    request.sortDescriptors = [
      NSSortDescriptor(key: #keyPath(StoredMachine.i_gameIndex), ascending: true),
      NSSortDescriptor(key: #keyPath(StoredMachine.z_number), ascending: true),
    ]
    return request
  }
}
