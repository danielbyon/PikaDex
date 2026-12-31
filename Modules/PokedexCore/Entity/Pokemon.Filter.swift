//
//  StoredPokemon.Filter.swift
//  Pokedex
//
//  Created by Daniel Byon on 5/19/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import AppSupport
import SwiftUI

extension StoredPokemon {
  /// Criteria for filtering and sorting the Pokémon list.
  public struct Filter: Codable {
    //    public class Filter: ObservableObject, Codable {

    //        @Published
    /// Pokédex used to restrict the species list.
    public var filterBy: FilterBy
    //        {
    //            willSet {
    //                objectWillChange.send()
    //            }
    //        }
    //        @Published
    /// Field used to order matching Pokémon.
    public var sortBy: SortBy
    //        {
    //            willSet {
    //                objectWillChange.send()
    //            }
    //        }
    //        @Published
    /// Direction in which to sort the results.
    public var sortOrder: SortOrder
    //        {
    //            willSet {
    //                objectWillChange.send()
    //            }
    //        }

    /// Creates the initial species filter for the selected game.
    public static func defaultFilter(forGame game: Game) -> Filter {
      Filter(filterBy: game.nationalFilterBy, sortBy: .number, sortOrder: .ascending)
    }

    /// Choice of Pokédex for a species search.
    public struct FilterBy: Codable {
      /// Display title for this Pokémon filter.
      public let title: String
      /// Stored field used to filter the fetch.
      public let keyPath: String
    }

    /// Available sort keys for Pokémon.
    public enum SortBy: String, CaseIterable, Codable {
      case number
      case name
    }

    /// Direction of the result ordering.
    public enum SortOrder: String, CaseIterable, Codable {
      case ascending = "Ascending"
      case descending = "Descending"
    }

    private enum CodingKeys: String, CodingKey {
      case filterBy
      case sortBy
      case sortOrder
    }

    /// Combines a Pokédex selection with its sort field and direction.
    public init(filterBy: FilterBy, sortBy: SortBy, sortOrder: SortOrder) {
      self.filterBy = filterBy
      self.sortBy = sortBy
      self.sortOrder = sortOrder
    }

    /// Restores the saved filter from its encoded representation.
    public init(from decoder: Decoder) throws {
      let container = try decoder.container(keyedBy: CodingKeys.self)
      self.filterBy = try container.decode(FilterBy.self, forKey: .filterBy)
      self.sortBy = try container.decode(SortBy.self, forKey: .sortBy)
      self.sortOrder = try container.decode(SortOrder.self, forKey: .sortOrder)
    }

    /// Writes the Pokémon filter fields to the supplied encoder.
    public func encode(to encoder: Encoder) throws {
      var container = encoder.container(keyedBy: CodingKeys.self)
      try container.encode(filterBy, forKey: .filterBy)
      try container.encode(sortBy, forKey: .sortBy)
      try container.encode(sortOrder, forKey: .sortOrder)
    }
  }
}

extension StoredPokemon.Filter: Equatable {
  /// Compares the filter criteria, sort key and direction.
  public static func == (lhs: StoredPokemon.Filter, rhs: StoredPokemon.Filter) -> Bool {
    lhs.filterBy == rhs.filterBy && lhs.sortBy == rhs.sortBy && lhs.sortOrder == rhs.sortOrder
  }
}

extension StoredPokemon.Filter: Hashable {}

extension StoredPokemon.Filter: Identifiable {
  /// Identity used to distinguish Pokémon filter entries.
  public var id: String { filterBy.id + sortBy.id + sortOrder.id }
}

extension StoredPokemon.Filter: UserDefaultPersistable {}

extension StoredPokemon.Filter.FilterBy: Equatable {}

extension StoredPokemon.Filter.FilterBy: Hashable {}

extension StoredPokemon.Filter.FilterBy: Identifiable {
  /// Uses `title` to identify this value.
  public var id: String { title }
}

extension StoredPokemon.Filter.SortBy: Equatable {}

extension StoredPokemon.Filter.SortBy: Hashable {}

extension StoredPokemon.Filter.SortBy: Identifiable {
  /// Uses `rawValue` to identify this value.
  public var id: String { rawValue }
}

extension StoredPokemon.Filter.SortOrder: Equatable {}

extension StoredPokemon.Filter.SortOrder: Hashable {}

extension StoredPokemon.Filter.SortOrder: Identifiable {
  /// Uses `rawValue` to identify this value.
  public var id: String { rawValue }
}
