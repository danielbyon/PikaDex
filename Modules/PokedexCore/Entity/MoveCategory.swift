//
//  MoveCategory.swift
//
//
//  Created by Daniel Byon on 1/27/20.
//

import Foundation

/// Classification of a move as physical, special or status.
public enum MoveCategory: String, Codable, Hashable {
  case physical
  case status
  case special
  case varies
}
