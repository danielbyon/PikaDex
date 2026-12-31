//
//  TypeSelector.swift
//
//
//  Created by Daniel Byon on 10/22/22.
//

import PokedexUI
import SwiftUI

/// A picker for one elemental type.
public struct TypeSelector: View {
  let title: String

  @Binding
  var selectedType: PokemonType

  private var types: [PokemonType] { PokemonType.allCases.sorted() }

  /// Binds the picker to one of the selected types.
  public init(title: String, selectedType: Binding<PokemonType>) {
    self.title = title
    _selectedType = selectedType
  }

  /// A picker bound to the selected Pokémon type.
  public var body: some View {
    Picker(selection: $selectedType, label: Text(title).monospacedBody()) {
      ForEach(types) { type in Text(type.rawValue).monospacedBody().tag(type) }
    }
  }
}

struct TypeSelector_Previews: PreviewProvider {
  @State
  private static var selectedType: PokemonType = .fire

  static var previews: some View { TypeSelector(title: "Primary Type", selectedType: $selectedType) }
}
