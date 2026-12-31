//
//  PokemonView.swift
//
//
//  Created by Daniel Byon on 9/21/22.
//

import PokedexCore
import PokedexUI
import SwiftUI

/// Detail screen for the selected Pokémon.
public struct PokemonView: View {
  /// Source of the Pokémon displayed by the detail screen.
  public typealias PokemonProvider = (Int) -> Pokemon?

  @Query
  private var pokemonDetailQuery: QueryResults<PokemonDetail>
  @State
  private var currentFormIndex = 0

  let pokedex: Pokedex
  let initialFormName: String?
  let pokemonDetailFilter: PokemonDetailFilter
  private let previousPokemonProvider: PokemonProvider?
  private let nextPokemonProvider: PokemonProvider?

  private var pokemonDetail: PokemonDetail? { pokemonDetailQuery.first }

  private var resolvedInitialFormName: String? {
    guard let initialFormName, let pokemonDetail, pokemonDetail.forms.contains(where: { $0.name == initialFormName })
    else { return nil }
    return initialFormName
  }

  /// Details for the selected Pokémon and its current form.
  public var body: some View {
    Group {
      if let pokemonDetail {
        PokemonContentView(
          currentFormIndex: $currentFormIndex,
          viewModel: .init(pokemon: pokemonDetail, pokedex: pokedex),
        )
      } else {
        Color.clear
      }
    }
    .toolbar {
      ToolbarItemGroup(placement: .navigationBarLeading) { HomeButton() }
      ToolbarItemGroup {
        if let pokemonDetail {
          if let previousPokemonProvider {
            Button {
              guard let pokemon = previousPokemonProvider(pokemonDetail.index) else { return }
              $pokemonDetailQuery.wrappedValue = .init(pokemon: pokemon)
              currentFormIndex = 0
            } label: {
              Image(systemName: "chevron.backward")
            }
            .disabled(previousPokemonProvider(pokemonDetail.index) == nil)
          }
          if let nextPokemonProvider {
            Button {
              guard let pokemon = nextPokemonProvider(pokemonDetail.index) else { return }
              $pokemonDetailQuery.wrappedValue = .init(pokemon: pokemon)
              currentFormIndex = 0
            } label: {
              Image(systemName: "chevron.forward")
            }
            .disabled(nextPokemonProvider(pokemonDetail.index) == nil)
          }
        }
      }
    }
    .onAppear { $pokemonDetailQuery.wrappedValue = pokemonDetailFilter }
    .onChange(of: pokemonDetail) { _, newValue in updateCurrentFormIndexIfNecessary() }
  }

  /// Opens the species page, optionally starting at a named form.
  public init(pokemon: Pokemon, pokedex: Pokedex, initialFormName: String? = nil) {
    self.pokedex = pokedex
    self.initialFormName = initialFormName
    self.pokemonDetailFilter = .init(pokemon: pokemon)
    self.previousPokemonProvider = nil
    self.nextPokemonProvider = nil
  }

  /// Supplies adjacent Pokémon for navigation through a list.
  public init(
    pokemon: Pokemon,
    pokedex: Pokedex,
    previousPokemonProvider: PokemonProvider?,
    nextPokemonProvider: PokemonProvider?,
  ) {
    self.pokedex = pokedex
    self.initialFormName = nil
    self.pokemonDetailFilter = .init(pokemon: pokemon)
    self.previousPokemonProvider = previousPokemonProvider
    self.nextPokemonProvider = nextPokemonProvider
  }

  /// Opens the detail page at a specific form.
  public init(pokemonDetailForm: PokemonDetailForm, pokedex: Pokedex) {
    self.pokedex = pokedex
    self.initialFormName = pokemonDetailForm.name
    self.pokemonDetailFilter = .init(name: pokemonDetailForm.pokemonName, game: pokemonDetailForm.game)
    self.previousPokemonProvider = nil
    self.nextPokemonProvider = nil
  }

  /// Opens a form chosen from an ability's Pokémon list.
  public init(abilityPokemonForm: AbilityPokemonForm, pokedex: Pokedex) {
    self.pokedex = pokedex
    self.initialFormName = abilityPokemonForm.name
    self.pokemonDetailFilter = .init(name: abilityPokemonForm.pokemonName, game: abilityPokemonForm.game)
    self.previousPokemonProvider = nil
    self.nextPokemonProvider = nil
  }

  /// Opens a form chosen from an evolution family.
  public init(evolutionPokemonForm: Evolution.PokemonForm, pokedex: Pokedex) {
    self.pokedex = pokedex
    self.initialFormName = evolutionPokemonForm.formName
    self.pokemonDetailFilter = .init(name: evolutionPokemonForm.name, game: evolutionPokemonForm.game)
    self.previousPokemonProvider = nil
    self.nextPokemonProvider = nil
  }

  /// Opens a form chosen from a move's learnset.
  public init(learnsetPokemonForm: LearnsetPokemonForm) {
    self.pokedex = .national
    self.initialFormName = learnsetPokemonForm.formName
    self.pokemonDetailFilter = .init(name: learnsetPokemonForm.name, game: learnsetPokemonForm.game)
    self.previousPokemonProvider = nil
    self.nextPokemonProvider = nil
  }

  private func updateCurrentFormIndexIfNecessary() {
    guard let initialFormName, let pokemonDetail,
      let formIndex = pokemonDetail.forms.firstIndex(where: { $0.name == initialFormName })
    else { return }
    currentFormIndex = formIndex
  }
}
