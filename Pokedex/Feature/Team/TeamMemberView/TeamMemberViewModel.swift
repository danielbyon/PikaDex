//
//  TeamMemberViewModel.swift
//  
//
//  Created by Daniel Byon on 10/30/22.
//

import Dependencies
import PokedexUI
import SwiftUI

/// Main-actor observable editor state for one team member.
@MainActor
public final class TeamMemberViewModel: ObservableObject {

    @Published private(set) var teamMember: TeamMember

    private var pokemonFormFilter: PokemonDetailFormFilter {
        PokemonDetailFormFilter(
            pokemonName: teamMember.pokemon,
            formName: teamMember.formName,
            game: teamMember.game
        )
    }

    var pokemonForm: PokemonDetailForm {
        try! dataStore.fetch(PokemonDetailForm.self, filter: pokemonFormFilter).first!
    }

    /// Looks up the member's form in the data store captured by this model.
    var availablePokemonForm: PokemonDetailForm? {
        try? dataStore.fetch(PokemonDetailForm.self, filter: pokemonFormFilter).first
    }

    var ability: Ability? {
        get {
            guard let abilityName = teamMember.ability else { return nil }
            return try? dataStore.fetch(Ability.self, filter: AbilityFilter(
                game: teamMember.game,
                query: .exact(abilityName)
            )).first
        }
        set { updateMember(\.ability, to: newValue?.name) }
    }

    var game: Game { teamMember.game }

    var heldItem: Item? {
        get {
            guard let itemName = teamMember.heldItem else { return nil }
            return try? dataStore.fetch(Item.self, filter: ItemFilter(
                game: teamMember.game,
                query: .exact(itemName)
            )).first
        }
        set { updateMember(\.heldItem, to: newValue?.name) }
    }

    var ivRange: Range<Int> {
        if game.teamBuildingRulesGeneration < 3 {
            return 0..<16
        } else {
            return 0..<32
        }
    }

    var level: Double {
        get { Double(teamMember.level) }
        set { updateMember(\.level, to: Int(newValue)) }
    }

    var moves: [Move] { [move1, move2, move3, move4].compactMap { $0 } }

    var move1: Move? {
        get { fetchMove(forName: teamMember.move1) }
        set { updateMember(\.move1, to: newValue?.name) }
    }
    var move2: Move? {
        get { fetchMove(forName: teamMember.move2) }
        set { updateMember(\.move2, to: newValue?.name) }
    }
    var move3: Move? {
        get { fetchMove(forName: teamMember.move3) }
        set { updateMember(\.move3, to: newValue?.name) }
    }
    var move4: Move? {
        get { fetchMove(forName: teamMember.move4) }
        set { updateMember(\.move4, to: newValue?.name) }
    }

    var nature: Nature {
        get {
            guard let rawValue = teamMember.nature else { return .calm }
            return Nature[rawValue] ?? .calm
        }
        set {
            updateMember(\.nature, to: newValue.name)
        }
    }

    private let initialTeam: Team
    private let teamGame: Game
    @Dependency(\.pokedexDataStore) private var dataStore
    @Dependency(\.teamStore) private var teamStore

    /// Creates an editor for a member of a saved team in the member's game.
    public convenience init(teamMember: TeamMember, team: Team) {
        self.init(teamMember: teamMember, team: team, game: teamMember.game)
    }

    init(teamMember: TeamMember, team: Team, game: Game) {
        self.teamMember = teamMember
        self.initialTeam = team
        self.teamGame = game
    }

    /// Writes one editor field through to the latest saved member.
    func binding<Value>(for field: WritableKeyPath<TeamMember, Value>) -> Binding<Value> {
        Binding {
            self.teamMember[keyPath: field]
        } set: { value in
            self.updateMember(field, to: value)
        }
    }

    func refresh(from member: TeamMember) {
        if teamMember != member {
            teamMember = member
        }
    }

    private func updateMember<Value>(_ field: WritableKeyPath<TeamMember, Value>, to value: Value) {
        guard var team = teamStore.getTeams(forGame: teamGame).first(where: { $0.internalID == initialTeam.internalID }),
              let index = team.members.firstIndex(where: { $0.internalID == teamMember.internalID }) else { return }

        team.members[index][keyPath: field] = value
        teamStore.saveTeam(team, forGame: teamGame)
        refresh(from: team.members[index])
    }

    func remainingEVRange(forStatType statType: StatType) -> Range<Int> {
        if game.teamBuildingRulesGeneration < 3 {
            return 0..<32
        } else {
            var endValue = 510
            if statType != .hp {
                endValue -= teamMember.hp.ev
            }
            if statType != .attack {
                endValue -= teamMember.attack.ev
            }
            if statType != .defense {
                endValue -= teamMember.defense.ev
            }
            if statType != .specialAttack {
                endValue -= teamMember.specialAttack.ev
            }
            if statType != .specialDefense {
                endValue -= teamMember.specialDefense.ev
            }
            if statType != .speed {
                endValue -= teamMember.speed.ev
            }

            let minimumEndValue: Int
            if game.teamBuildingRulesGeneration < 6 {
                minimumEndValue = 255
            } else {
                minimumEndValue = 252
            }

            return 0..<(min(minimumEndValue, endValue) + 1) // Add one for ..< range
        }
    }

    private func fetchMove(forName name: String?) -> Move? {
        guard let name else { return nil }
        return try? dataStore.fetch(
            Move.self,
            filter: MoveFilter(
                game: teamMember.game,
                query: .exact(name)
            )
        ).first
    }

}

extension TeamMemberViewModel: @MainActor Equatable {

    public static func == (lhs: TeamMemberViewModel, rhs: TeamMemberViewModel) -> Bool {
        lhs.teamMember == rhs.teamMember
        && lhs.initialTeam == rhs.initialTeam
    }

}

extension TeamMemberViewModel: @MainActor Hashable {

    public func hash(into hasher: inout Hasher) {
        hasher.combine(teamMember.internalID)
        hasher.combine(initialTeam.internalID)
    }

}
