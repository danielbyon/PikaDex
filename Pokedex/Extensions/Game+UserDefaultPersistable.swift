//
//  Game+UserDefaultPersistable.swift
//  Pokedex
//
//  Created by Daniel Byon on 5/24/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import AppSupport
import Foundation
import PokedexCore

// The app owns the preferences adapter that persists Game by raw value.
// swift-format-ignore: AvoidRetroactiveConformances
extension Game: @retroactive UserDefaultPersistable {}
