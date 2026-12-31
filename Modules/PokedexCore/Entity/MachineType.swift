//
//  MachineType.swift
//
//
//  Created by Daniel Byon on 2/17/20.
//

import Foundation

/// Kind of machine used to teach a move.
public enum MachineType: String, CaseIterable, Codable, Identifiable {
  case tm = "TM"
  case hm = "HM"
  case tr = "TR"

  /// Uses `rawValue` to identify this value.
  public var id: String { rawValue }

  /// Numeric code used to store the machine type.
  public var intValue: Int {
    switch self {
    case .tm: return 0
    case .hm: return 1
    case .tr: return 2
    }
  }

  /// Decodes the numeric machine type stored in the catalog.
  public init?(intValue: Int) {
    switch intValue {
    case 0: self = .tm
    case 1: self = .hm
    case 2: self = .tr
    default: return nil
    }
  }
}
