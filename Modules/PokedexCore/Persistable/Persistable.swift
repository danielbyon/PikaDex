//
//  Persistable.swift
//
//
//  Created by Daniel Byon on 11/4/22.
//

import CoreData
import Foundation

/// A value that can produce a managed object for storage.
public protocol Persistable {
  associatedtype ModelType: NSManagedObject

  func makeModelObject(context: NSManagedObjectContext) -> ModelType
}
