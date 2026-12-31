//
//  MoveDetailFilter.swift
//
//
//  Created by Daniel Byon on 9/29/22.
//

import CoreData
import Foundation

/// Fetch criteria for move detail records.
public struct MoveDetailFilter: QueryFilter {
  /// Managed object type returned by this fetch.
  public typealias ResultType = StoredMove

  /// Initial filter used when the caller supplies none.
  public static var `default`: MoveDetailFilter { return .init() }

  /// Creates the default move detail request.
  public init() {}

  /// Builds the Core Data request for this filter.
  public func makeFetchRequest() throws -> NSFetchRequest<StoredMove> {
    throw QueryError.unsupportedFilter("MoveDetailFilter has no concrete query definition")
  }
}
