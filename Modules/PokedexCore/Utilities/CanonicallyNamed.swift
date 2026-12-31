//
//  CanonicallyNamed.swift
//  Pokedex
//
//  Created by Daniel Byon on 5/7/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// An entry with a normalized name for matching.
public protocol CanonicallyNamed { var canonicalName: String { get } }
