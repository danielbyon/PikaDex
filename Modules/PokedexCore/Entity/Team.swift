//
//  Team.swift
//  Pokedex
//
//  Created by Daniel Byon on 6/22/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// A named group of Pokémon saved together.
public struct Team: Codable {
  /// Name used to identify this team.
  public var name: String
  /// Pokémon on this team.
  public var members: [TeamMember]
  /// Persistent identifier retained when the user edits the record.
  public let internalID: UUID

  /// Creates a team or restores one with its existing identifier.
  public init(name: String, members: [TeamMember] = [], internalID: UUID = .init()) {
    self.name = name
    self.members = members
    self.internalID = internalID
  }
}

extension Team: Comparable {
  /// Sorts teams by name and breaks ties by UUID.
  public static func < (lhs: Team, rhs: Team) -> Bool {
    if lhs.name == rhs.name {
      return lhs.internalID.uuidString < rhs.internalID.uuidString
    } else {
      return lhs.name < rhs.name
    }
  }
}

extension Team: Hashable {}

extension Team: Identifiable {
  /// Uses `internalID.uuidString` to identify this value.
  public var id: String { internalID.uuidString }
}
