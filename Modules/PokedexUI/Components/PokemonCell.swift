//
//  PokemonCell.swift
//
//
//  Created by Daniel Byon on 9/20/22.
//

import PokedexCore
import SwiftUI

/// A list row for Pokémon details.
public struct PokemonCell: View {
  let name: String
  let formName: String?
  let number: String
  let primaryType: PokemonType
  let secondaryType: PokemonType?
  let spriteName: String

  /// A row that adapts to the space available for the form name.
  public var body: some View {
    Group {
      if formName != nil {
        ViewThatFits(in: .horizontal) {
          row
          VStack(alignment: .leading) {
            identity
            types
          }
        }
      } else {
        row
      }
    }
    .contentShape(Rectangle())
  }

  private var row: some View {
    HStack(spacing: 0) {
      identity
      Spacer(minLength: 2)
      types
    }
  }

  private var identity: some View {
    HStack(spacing: 4) {
      Sprite(spriteName, bundle: .resources, width: 40.0).accessibilityHidden(true)
      Text(number).monospacedBody().frame(alignment: .trailing)
      VStack(alignment: .leading) {
        Text(name).monospacedBody()
        if let formName, formName != name { Text(formName).monospacedCaption() }
      }
      .frame(alignment: .leading)
    }
  }

  private var types: some View {
    VStack(spacing: 2) {
      Badge(pokemonType: primaryType, equalWidths: true, isSmall: true)
      if let secondaryType = secondaryType { Badge(pokemonType: secondaryType, equalWidths: true, isSmall: true) }
    }
    .accessibilityElement(children: .ignore)
    .accessibilityLabel([primaryType.rawValue, secondaryType?.rawValue].compactMap { $0 }.joined(separator: ", "))
  }

  /// Uses the selected Pokédex to number the species.
  public init(pokemon: Pokemon, pokedex: Pokedex) {
    self.name = pokemon.name
    self.formName = nil
    self.number = pokemon.pokedexNumbers.formattedNumber(for: pokedex)
    self.primaryType = pokemon.primaryType
    self.secondaryType = pokemon.secondaryType
    self.spriteName = pokemon.spriteName
  }

  /// Shows a matching form from the type checker.
  public init(match: PokemonReferenceQueries.TypeMatch) {
    name = match.pokemonName
    formName = match.formName
    number = PokedexNumberFormat.pokemonIndex.format(match.number)
    primaryType = match.primary
    secondaryType = match.secondary
    spriteName = match.sprite
  }

  /// Displays the details of a specific form.
  public init(pokemonForm: PokemonDetailForm) {
    self.name = pokemonForm.pokemonName
    self.formName = pokemonForm.name
    self.number = pokemonForm.pokedexNumbers.formattedNumber(for: .national)
    self.primaryType = pokemonForm.primaryType
    self.secondaryType = pokemonForm.secondaryType
    self.spriteName = pokemonForm.spriteName
  }

  /// Shows a form that can learn the selected move.
  public init(learnsetPokemonForm: LearnsetPokemonForm) {
    self.name = learnsetPokemonForm.name
    self.formName = learnsetPokemonForm.formName
    self.number = learnsetPokemonForm.pokedexNumbers.formattedNumber(for: .national)
    self.primaryType = learnsetPokemonForm.primaryType
    self.secondaryType = learnsetPokemonForm.secondaryType
    self.spriteName = learnsetPokemonForm.spriteName
  }

  /// Shows a form associated with the selected ability.
  public init(abilityPokemonForm: AbilityPokemonForm) {
    self.name = abilityPokemonForm.pokemonName
    self.formName = abilityPokemonForm.name
    number = abilityPokemonForm.pokedexNumbers.formattedNumber(for: .national)
    primaryType = abilityPokemonForm.primaryType
    secondaryType = abilityPokemonForm.secondaryType
    spriteName = abilityPokemonForm.spriteName
  }
}

struct ListPokemonCell_Previews: PreviewProvider {
  static var previews: some View { PokemonCell(pokemon: .charizard, pokedex: .national) }
}

extension Pokemon {
  fileprivate func formattedPokedexNumber(for pokedex: Pokedex) -> String {
    PokedexNumberFormat.pokemonIndex.format(number(for: pokedex))
  }
}
