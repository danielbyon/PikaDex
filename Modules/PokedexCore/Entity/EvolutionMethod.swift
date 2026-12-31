//
//  EvolutionMethod.swift
//  Pokedex
//
//  Created by Daniel Byon on 5/11/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// Trigger for an evolution, including any required resources.
public enum EvolutionMethod {
  case completeBattlePerformingAction(String)
  case friendship
  case levelUp(Int)
  case levelUpHoldingItem(StoredItem)
  case levelUpInArea(String)
  case levelUpKnowingMove(StoredMove)
  case levelUpWithPartyMember(StoredPokemon)
  case levelUpWithStats(String)
  case other(String)
  case trade
  case tradeForPokemon(StoredPokemon)
  case tradeHoldingItem(StoredItem)
  case trainerAction(String)
  case useItem(StoredItem)
}

extension EvolutionMethod {
  /// Values used to store the evolution method in the catalog.
  public var stringsForPersistence: (name: String, data: String) {
    switch self {
    case .completeBattlePerformingAction(let string): return ("completeBattlePerformingAction", string)
    case .friendship: return ("friendship", "")
    case .levelUp(let level): return ("levelUp", String(describing: level))
    case .levelUpHoldingItem: return ("levelUpHoldingItem", "")
    case .levelUpInArea(let string): return ("levelUpInArea", string)
    case .levelUpKnowingMove: return ("levelUpKnowingMove", "")
    case .levelUpWithPartyMember: return ("levelUpWithPartyMember", "")
    case .levelUpWithStats(let string): return ("levelUpWithStats", string)
    case .other(let string): return ("other", string)
    case .trade: return ("trade", "")
    case .tradeForPokemon: return ("tradeForPokemon", "")
    case .tradeHoldingItem: return ("tradeHoldingItem", "")
    case .trainerAction(let string): return ("trainerAction", string)
    case .useItem: return ("useItem", "")
    }
  }

  /// Item associated with this record.
  public var item: StoredItem? {
    switch self {
    case .levelUpHoldingItem(let item), .tradeHoldingItem(let item), .useItem(let item): return item
    case .completeBattlePerformingAction, .friendship, .levelUp, .levelUpInArea, .levelUpKnowingMove,
      .levelUpWithPartyMember, .levelUpWithStats, .other, .trade, .tradeForPokemon, .trainerAction:
      return nil
    }
  }

  /// Move associated with this entry.
  public var move: StoredMove? {
    switch self {
    case .levelUpKnowingMove(let move): return move
    case .completeBattlePerformingAction, .friendship, .levelUp, .levelUpHoldingItem, .levelUpInArea,
      .levelUpWithPartyMember, .levelUpWithStats, .other, .trade, .tradeForPokemon, .tradeHoldingItem, .trainerAction,
      .useItem:
      return nil
    }
  }

  /// Pokémon associated with this record.
  public var pokemon: StoredPokemon? {
    switch self {
    case .levelUpWithPartyMember(let pokemon), .tradeForPokemon(let pokemon): return pokemon
    case .completeBattlePerformingAction, .friendship, .levelUp, .levelUpHoldingItem, .levelUpInArea,
      .levelUpKnowingMove, .levelUpWithStats, .other, .trade, .tradeHoldingItem, .trainerAction, .useItem:
      return nil
    }
  }
}
