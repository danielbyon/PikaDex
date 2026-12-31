//
//  QueryResults.swift
//  Pokedex
//
//  Created by Daniel Byon on 10/19/21.
//  Copyright © 2021 Daniel Byon. All rights reserved.
//

import Foundation

/// A stable, UI-safe description of why a query could not produce new rows.
///
/// The value deliberately excludes localized error text and underlying error
/// objects so views and tests can compare failures deterministically.
public enum QueryFailure: Equatable {
  case missingFilter
  case unsupportedFilter
  case requestConstruction
  case unavailableStore
  case fetch
}

/// The observable lifecycle of a SwiftUI query.
public enum QueryState: Equatable {
  case idle
  case loading
  case loaded
  case failed(QueryFailure)
}

/// Collection backed by a Core Data fetch.
public struct QueryResults<T: Queryable>: RandomAccessCollection {
  /// Number of elements in the collection.
  public var count: Int { results.count }
  /// Position of the first element, or the end index if empty.
  public var startIndex: Int { 0 }
  /// Position immediately after the last element.
  public var endIndex: Int { count }

  /// The state associated with this result snapshot.
  ///
  /// Loading and failed snapshots retain the last successfully fetched rows.
  public private(set) var state: QueryState

  private let results: NSArray
  private var cache: NSMutableDictionary

  init(results: NSArray = NSArray(), state: QueryState = .idle) {
    self.results = results
    self.state = state
    self.cache = .init(capacity: results.count)
  }

  func updating(state: QueryState) -> Self {
    var copy = self
    copy.state = state
    return copy
  }

  /// Projects the fetched object at the requested position.
  public subscript(position: Int) -> T {
    if let cached = cache[position] as? T { return cached }
    // The fetch request fixes the managed object type behind this untyped collection.
    // swift-format-ignore: NeverForceUnwrap
    let object = results.object(at: position) as! T.Filter.ResultType
    let retVal = T(result: object)
    cache[position] = retVal
    return retVal
  }

  /// Presents the results through a transformation.
  public func map<U>(_ transform: @escaping (T) -> U) -> MappedQueryResults<T, U> {
    return MappedQueryResults(base: results, transform: transform)
  }
}

/// A view of query results with a transformation applied.
public struct MappedQueryResults<Base, Target>: RandomAccessCollection {
  /// Type returned when accessing a mapped result.
  public typealias Element = Target

  /// Number of elements in the collection.
  public var count: Int { base.count }
  /// Position of the first element, or the end index if empty.
  public var startIndex: Int { 0 }
  /// Position immediately after the last element.
  public var endIndex: Int { count }

  private let base: NSArray
  private let transform: (Base) -> Target
  private var cache: NSMutableDictionary

  init(base: NSArray, transform: @escaping (Base) -> Target) {
    self.base = base
    self.transform = transform
    self.cache = .init(capacity: base.count)
  }

  /// Projects the fetched object at the requested position.
  public subscript(position: Int) -> Target {
    if let cached = cache[position] as? Target { return cached }
    // Preserve the existing trap if a raw row cannot be cast to the transform’s input type.
    // swift-format-ignore: NeverForceUnwrap
    let base = base.object(at: position) as! Base
    let retVal = transform(base)
    cache[position] = retVal
    return retVal
  }
}

//public struct ErasedQueryResults<T>: RandomAccessCollection {
//
//    public var count: Int { base.count }
//    public var startIndex: Int { 0 }
//    public var endIndex: Int { count }
//
//    private let base: any RandomAccessCollection
//
//    init<Base>(base: Base) where Base: RandomAccessCollection {
//        self.base = base
//    }
//
//    public subscript(position: Int) -> T {
//        return getObject(atPosition: position, collection: base)
//    }
//
//    private func getObject(atPosition position: Int, collection: some RandomAccessCollection) -> T {
//        return collection[collection.startIndex.advanced(by: position)] as! T
//    }
//
//}
