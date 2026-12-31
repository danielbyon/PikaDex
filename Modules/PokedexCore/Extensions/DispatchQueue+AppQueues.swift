//
//  DispatchQueue+App.swift
//
//
//  Created by Daniel Byon on 10/27/22.
//

import Foundation

extension DispatchQueue {
  /// Queue for high-priority application work.
  public static let appHighPriority = DispatchQueue(label: "com.danielbyon.pokedex.uiSupport", qos: .userInitiated)

  /// Queue for regular application processing.
  public static let appProcessing = DispatchQueue(label: "com.danielbyon.pokedex.processing", qos: .utility)

  /// Queue for background maintenance.
  public static let appMaintenance = DispatchQueue(label: "com.danielbyon.pokedex.maintenance", qos: .background)
}
