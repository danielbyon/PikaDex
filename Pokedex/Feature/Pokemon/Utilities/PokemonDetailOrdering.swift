//
//  PokemonDetailOrdering.swift
//  Pokedex
//
//  Created by Daniel Byon on 11/11/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import PokedexUI
import SwiftUI

/// Main-actor observable ordering preferences used by Pokémon detail views.
@MainActor
public final class PokemonDetailOrdering: ObservableObject {
  /// Sections in the user's preferred order.
  @Published
  public private(set) var sections: [PokemonDetailSection] = PokemonDetailSection.allCases {
    didSet { storedOrdering = try? JSONEncoder().encode(sections) }
  }

  @AppStorage("PokemonDetailOrdering", store: .appGroup)
  private var storedOrdering: Data?

  /// Loads the section order for the Pokémon detail page.
  public init() {
    if let storedOrdering = storedOrdering,
      let decoded = try? JSONDecoder().decode([PokemonDetailSection].self, from: storedOrdering)
    {
      sections = decoded
    } else {
      sections = PokemonDetailSection.allCases
    }
  }

  /// Moves sections to the requested position.
  public func update(from: IndexSet, to: Int) { sections.move(fromOffsets: from, toOffset: to) }

  /// Restores the default section order.
  public func reset() { sections = PokemonDetailSection.allCases }
}
