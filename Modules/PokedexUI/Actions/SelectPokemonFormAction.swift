//
//  SelectPokemonFormAction.swift
//
//
//  Created by Daniel Byon on 10/23/22.
//

import SwiftUI

/// Action passed through the environment to handle a form selection.
public struct SelectPokemonFormAction {
  private let action: (PokemonDetailForm) -> Void

  init(action: @escaping (PokemonDetailForm) -> Void) { self.action = action }

  /// Forwards the selected form to its handler.
  public func callAsFunction(_ pokemonForm: PokemonDetailForm) { action(pokemonForm) }
}

struct SelectPokemonFormActionKey: EnvironmentKey {
  static var defaultValue: SelectPokemonFormAction { .init { _ in debugPrint("No select pokemon form closure set") } }
}

extension EnvironmentValues {
  /// Handler for form selections in this view hierarchy.
  public var selectPokemonForm: SelectPokemonFormAction {
    get { self[SelectPokemonFormActionKey.self] }
    set { self[SelectPokemonFormActionKey.self] = newValue }
  }
}

extension View {
  /// Supplies a form selection handler to descendant views.
  public func onSelectPokemonForm(action: @escaping (PokemonDetailForm) -> Void) -> some View {
    environment(\.selectPokemonForm, .init(action: action))
  }
}
