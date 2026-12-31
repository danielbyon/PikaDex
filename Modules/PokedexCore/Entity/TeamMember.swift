//
//  TeamMember.swift
//  Pokedex
//
//  Created by Daniel Byon on 6/22/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation

/// A Pokémon's configuration on a saved team.
public struct TeamMember: Codable {
  /// Pokémon associated with this record.
  public var pokemon: String
  /// Name of the specific Pokémon form.
  public var formName: String
  /// User-assigned name for this team member.
  public var nickname: String
  /// Level used to calculate battle stats.
  public var level: Int

  /// Hit points.
  public var hp: Stat
  /// Physical attack stat.
  public var attack: Stat
  /// Physical defense stat.
  public var defense: Stat
  /// Special attack stat.
  public var specialAttack: Stat
  /// Special defense stat.
  public var specialDefense: Stat
  /// Speed stat used in turn ordering.
  public var speed: Stat

  /// Move assigned to slot 1.
  public var move1: String?
  /// Move assigned to slot 2.
  public var move2: String?
  /// Move assigned to slot 3.
  public var move3: String?
  /// Move assigned to slot 4.
  public var move4: String?
  /// Nature applied when calculating stats.
  public var nature: String?
  /// Ability selected for this Pokémon.
  public var ability: String?
  /// Item carried into battle.
  public var heldItem: String?
  /// Friendship value for this team member.
  public var happiness: Int
  /// Whether to display the shiny appearance.
  public var isShiny: Bool
  /// Gender selected for this team member.
  public var gender: Gender

  /// Game or aggregate dataset this entry belongs to.
  public let game: Game
  /// Persistent identifier retained when the user edits the record.
  public let internalID: UUID

  /// The member's six battle stats.
  public var allStats: [Stat] { [hp, attack, defense, specialAttack, specialDefense, speed].compactMap { $0 } }

  /// Battle value for HP after applying the member’s settings.
  public var calculatedHP: Int {
    hp.isCalculated
      ? StatCalculator.calculateStat(
        statType: .hp,
        baseValue: hp.baseValue,
        iv: hp.iv,
        ev: hp.ev,
        level: Int(level),
        nature: resolvedNature,
        game: game,
      ) : hp.value
  }
  /// Battle value for attack after applying the member’s settings.
  public var calculatedAttack: Int {
    attack.isCalculated
      ? StatCalculator.calculateStat(
        statType: .attack,
        baseValue: attack.baseValue,
        iv: attack.iv,
        ev: attack.ev,
        level: Int(level),
        nature: resolvedNature,
        game: game,
      ) : attack.value
  }
  /// Battle value for defense after applying the member’s settings.
  public var calculatedDefense: Int {
    defense.isCalculated
      ? StatCalculator.calculateStat(
        statType: .defense,
        baseValue: defense.baseValue,
        iv: defense.iv,
        ev: defense.ev,
        level: Int(level),
        nature: resolvedNature,
        game: game,
      ) : defense.value
  }
  /// Battle value for special attack after applying the member’s settings.
  public var calculatedSpecialAttack: Int {
    specialAttack.isCalculated
      ? StatCalculator.calculateStat(
        statType: .specialAttack,
        baseValue: specialAttack.baseValue,
        iv: specialAttack.iv,
        ev: specialAttack.ev,
        level: Int(level),
        nature: resolvedNature,
        game: game,
      ) : specialAttack.value
  }
  /// Battle value for special defense after applying the member’s settings.
  public var calculatedSpecialDefense: Int {
    specialDefense.isCalculated
      ? StatCalculator.calculateStat(
        statType: .specialDefense,
        baseValue: specialDefense.baseValue,
        iv: specialDefense.iv,
        ev: specialDefense.ev,
        level: Int(level),
        nature: resolvedNature,
        game: game,
      ) : specialDefense.value
  }
  /// Battle value for speed after applying the member’s settings.
  public var calculatedSpeed: Int {
    speed.isCalculated
      ? StatCalculator.calculateStat(
        statType: .speed,
        baseValue: speed.baseValue,
        iv: speed.iv,
        ev: speed.ev,
        level: Int(level),
        nature: resolvedNature,
        game: game,
      ) : speed.value
  }

  private var resolvedNature: Nature {
    guard let nature else { return .hardy }
    return Nature[nature] ?? .hardy
  }

  /// Inputs and optional override for one battle stat.
  public struct Stat: Codable {
    /// Stat before applying individual and effort values.
    public let baseValue: Int
    /// Effort value from training.
    public var ev: Int
    /// Individual value for this stat.
    public var iv: Int
    /// Whether to derive the stat from the member's configuration.
    public var isCalculated: Bool
    /// Explicit stat value when automatic calculation is off.
    public var value: Int

    //        private enum CodingKeys: String, CodingKey {
    //            case baseValue
    //            case ev
    //            case iv
    //            case isCalculated
    //            case value
    //        }

    /// Sets the inputs for a calculated stat or a manual override.
    public init(baseValue: Int, ev: Int, iv: Int, isCalculated: Bool = true, value: Int = 0) {
      self.baseValue = baseValue
      self.ev = ev
      self.iv = iv
      self.isCalculated = isCalculated
      self.value = value
    }

    //        public init(from decoder: Decoder) throws {
    //            let container = try decoder.container(keyedBy: CodingKeys.self)
    //            baseValue = try container.decode(Int.self, forKey: .baseValue)
    //            ev = try container.decode(Int.self, forKey: .ev)
    //            iv = try container.decode(Int.self, forKey: .iv)
    //            isCalculated = try container.decodeIfPresent(Bool.self, forKey: .isCalculated) ?? true
    //            value = try container.decodeIfPresent(Int.self, forKey: .value) ?? 0
    //        }
  }

  /// Restores a member with its moves, stats and saved identity.
  public init(
    pokemon: String,
    formName: String,
    nickname: String,
    level: Int,
    hp: Stat,
    attack: Stat,
    defense: Stat,
    specialAttack: Stat,
    specialDefense: Stat,
    speed: Stat,
    move1: String?,
    move2: String?,
    move3: String?,
    move4: String?,
    nature: String?,
    ability: String?,
    heldItem: String?,
    happiness: Int = 255,
    isShiny: Bool = false,
    gender: Gender = .unspecified,
    game: Game,
    internalID: UUID,
  ) {
    self.pokemon = pokemon
    self.formName = formName
    self.nickname = nickname
    self.level = level
    self.hp = hp
    self.attack = attack
    self.defense = defense
    self.specialAttack = specialAttack
    self.specialDefense = specialDefense
    self.speed = speed
    self.move1 = move1
    self.move2 = move2
    self.move3 = move3
    self.move4 = move4
    self.nature = nature
    self.ability = ability
    self.heldItem = heldItem
    self.happiness = happiness
    self.isShiny = isShiny
    self.gender = gender
    self.game = game
    self.internalID = internalID
  }

  /// Starts a new team member from the selected form.
  public init(pokemonForm: PokemonDetailForm) {
    self.init(
      pokemon: pokemonForm.pokemonName,
      formName: pokemonForm.name,
      nickname: "",
      level: 100,
      hp: .init(baseValue: pokemonForm.baseStats.hp, ev: 0, iv: 0, isCalculated: true, value: 0),
      attack: .init(baseValue: pokemonForm.baseStats.attack, ev: 0, iv: 0, isCalculated: true, value: 0),
      defense: .init(baseValue: pokemonForm.baseStats.defense, ev: 0, iv: 0, isCalculated: true, value: 0),
      specialAttack: .init(baseValue: pokemonForm.baseStats.specialAttack, ev: 0, iv: 0, isCalculated: true, value: 0),
      specialDefense: .init(
        baseValue: pokemonForm.baseStats.specialDefense,
        ev: 0,
        iv: 0,
        isCalculated: true,
        value: 0,
      ),
      speed: .init(baseValue: pokemonForm.baseStats.speed, ev: 0, iv: 0, isCalculated: true, value: 0),
      move1: nil,
      move2: nil,
      move3: nil,
      move4: nil,
      nature: nil,
      ability: pokemonForm.hasAbilities ? pokemonForm.primaryAbility?.name : nil,
      heldItem: nil,
      game: pokemonForm.game,
      internalID: .init(),
    )
  }
}

extension TeamMember: Hashable {}

extension TeamMember: Identifiable {
  /// Uses `internalID.uuidString` to identify this value.
  public var id: String { internalID.uuidString }
}

extension TeamMember.Stat: Hashable {}
