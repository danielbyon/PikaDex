//
//  Route.swift
//  Pokedex
//
//  Created by Daniel Byon on 9/9/22.
//  Copyright © 2022 Daniel Byon. All rights reserved.
//

import Foundation

/// A destination in the app's navigation hierarchy.
public enum Route: Hashable {
  case battleAssistant(BattleAssistant)
  case content(Content)
  case tab(Tab)
  case url(URL)

  /// Tools for checking battle matchups.
  public enum BattleAssistant { case selectPokemon(Game, onSelect: (PokemonDetailForm) -> Void) }

  /// Content associated with the selected route.
  public enum Content {
    case ability(_ ability: Ability, game: Game, pokedex: Pokedex)
    case abilityPokemonForm(_ pokemonForm: AbilityPokemonForm, pokedex: Pokedex)
    case evolutionPokemonForm(_ pokemonForm: Evolution.PokemonForm, pokedex: Pokedex)
    case item(_ item: Item)
    case learnset(_ pokemonForm: PokemonDetailForm, game: Game, learnsetType: LearnsetType)
    case learnsetPokemonForm(_ pokemonForm: LearnsetPokemonForm)
    case location(_ location: Location)
    case move(_ move: Move)
    case pokemon(
      _ pokemon: Pokemon,
      pokedex: Pokedex,
      previousPokemonProvider: ((Int) -> Pokemon?)?,
      nextPokemonProvider: ((Int) -> Pokemon?)?,
    )
    case pokemonDetailForm(_ pokemonDetailForm: PokemonDetailForm, pokedex: Pokedex)
    case pokemonLocations(_ pokemonDetailForm: PokemonDetailForm)
    /// The game and team UUID identify this saved team.
    /// Its view model is the live destination payload.
    case team(game: Game, teamID: UUID, viewModel: TeamViewModel)
    /// The game, team UUID, and member UUID identify this saved member.
    /// Its view model is the live editor payload.
    case teamMember(game: Game, teamID: UUID, memberID: UUID, viewModel: TeamMemberViewModel)
    case type(_ type: PokemonType, game: Game)
  }
}

extension Route.BattleAssistant: Equatable {
  /// Compares route values for equality.
  public static func == (lhs: Route.BattleAssistant, rhs: Route.BattleAssistant) -> Bool {
    switch (lhs, rhs) {
    case (.selectPokemon(let lGame, _), .selectPokemon(let rGame, _)): return lGame == rGame
    }
  }
}

extension Route.BattleAssistant: Hashable {
  /// Hashes the fields used to compare route values.
  public func hash(into hasher: inout Hasher) {
    switch self {
    case .selectPokemon(let game, _): hasher.combine(game)
    }
  }
}

extension Route.Content: Equatable {
  /// Compares route values for equality.
  public static func == (lhs: Route.Content, rhs: Route.Content) -> Bool {
    switch (lhs, rhs) {
    case (.ability(let lAbility, let lGame, let lPokedex), .ability(let rAbility, let rGame, let rPokedex)):
      return lAbility == rAbility && lGame == rGame && lPokedex == rPokedex
    case (.abilityPokemonForm(let lPokemonForm, let lPokedex), .abilityPokemonForm(let rPokemonForm, let rPokedex)):
      return lPokemonForm == rPokemonForm && lPokedex == rPokedex
    case (
      .evolutionPokemonForm(let lPokemonForm, let lPokedex), .evolutionPokemonForm(let rPokemonForm, let rPokedex),
    ): return lPokemonForm == rPokemonForm && lPokedex == rPokedex
    case (.item(let lItem), .item(let rItem)): return lItem == rItem
    case (
      .learnset(let lPokemonForm, let lGame, let lLearnsetType),
      .learnset(let rPokemonForm, let rGame, let rLearnsetType),
    ): return lPokemonForm == rPokemonForm && lGame == rGame && lLearnsetType == rLearnsetType
    case (.learnsetPokemonForm(let lPokemonForm), .learnsetPokemonForm(let rPokemonForm)):
      return lPokemonForm == rPokemonForm
    case (.location(let lLocation), .location(let rLocation)): return lLocation == rLocation
    case (.move(let lMove), .move(let rMove)): return lMove == rMove
    case (.pokemon(let lPokemon, let lPokedex, _, _), .pokemon(let rPokemon, let rPokedex, _, _)):
      return lPokemon == rPokemon && lPokedex == rPokedex
    case (
      .pokemonDetailForm(let lPokemonDetailForm, let lPokedex),
      .pokemonDetailForm(let rPokemonDetailForm, let rPokedex),
    ): return lPokemonDetailForm == rPokemonDetailForm && lPokedex == rPokedex
    case (.pokemonLocations(let lPokemonDetailForm), .pokemonLocations(let rPokemonDetailForm)):
      return lPokemonDetailForm == rPokemonDetailForm
    case (.team(let lGame, let lTeamID, _), .team(let rGame, let rTeamID, _)):
      return lGame == rGame && lTeamID == rTeamID
    case (
      .teamMember(let lGame, let lTeamID, let lMemberID, _), .teamMember(let rGame, let rTeamID, let rMemberID, _),
    ): return lGame == rGame && lTeamID == rTeamID && lMemberID == rMemberID
    case (.type(let lType, let lGame), .type(let rType, let rGame)): return lType == rType && lGame == rGame
    default: return false
    }
  }
}

extension Route.Content: Hashable {
  /// Hashes the fields used to compare route values.
  public func hash(into hasher: inout Hasher) {
    switch self {
    case .ability(let ability, let game, let pokedex):
      hasher.combine("ability")
      hasher.combine(ability)
      hasher.combine(game)
      hasher.combine(pokedex)
    case .abilityPokemonForm(let pokemonForm, let pokedex):
      hasher.combine("abilityPokemonForm")
      hasher.combine(pokemonForm)
      hasher.combine(pokedex)
    case .evolutionPokemonForm(let pokemonForm, let pokedex):
      hasher.combine("evolutionPokemonForm")
      hasher.combine(pokemonForm)
      hasher.combine(pokedex)
    case .item(let item):
      hasher.combine("item")
      hasher.combine(item)
    case .learnset(let pokemonForm, let game, let learnsetType):
      hasher.combine("learnset")
      hasher.combine(pokemonForm)
      hasher.combine(game)
      hasher.combine(learnsetType)
    case .learnsetPokemonForm(let pokemonForm):
      hasher.combine("learnsetPokemonForm")
      hasher.combine(pokemonForm)
    case .location(let location):
      hasher.combine("location")
      hasher.combine(location)
    case .move(let move):
      hasher.combine("move")
      hasher.combine(move)
    case .pokemon(let pokemon, let pokedex, _, _):
      hasher.combine("pokemon")
      hasher.combine(pokemon)
      hasher.combine(pokedex)
    case .pokemonDetailForm(let pokemonDetailForm, let pokedex):
      hasher.combine("pokemonDetailForm")
      hasher.combine(pokemonDetailForm)
      hasher.combine(pokedex)
    case .pokemonLocations(let pokemonDetailForm):
      hasher.combine("pokemonLocations")
      hasher.combine(pokemonDetailForm)
    case .team(let game, let teamID, _):
      hasher.combine("team")
      hasher.combine(game)
      hasher.combine(teamID)
    case .teamMember(let game, let teamID, let memberID, _):
      hasher.combine("teamMember")
      hasher.combine(game)
      hasher.combine(teamID)
      hasher.combine(memberID)
    case .type(let type, let game):
      hasher.combine("type")
      hasher.combine(type)
      hasher.combine(game)
    }
  }
}
