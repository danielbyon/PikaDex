//
//  TeamViewModel.swift
//  
//
//  Created by Daniel Byon on 10/28/22.
//

import Dependencies
import SwiftUI

/// Main-actor observable state for one team detail interface.
@MainActor
public final class TeamViewModel: ObservableObject {

    var name: Binding<String> {
        .init { [unowned self] in
            self.team.name
        } set: { [unowned self] name in
            self.updateTeam { team in
                team.name = name
                return true
            }
        }
    }

    @Published private(set) var team: Team
    @Published private(set) var members: [TeamMemberViewModel] = []

    let game: Game

    var canAddMembers: Bool {
        members.count < Self.maximumMemberCount
    }

    private static let maximumMemberCount = 6
    @Dependency(\.teamStore) private var teamStore

    /// Creates a detail model for a team already in the injected store.
    public init(
        team: Team,
        game: Game
    ) {
        self.team = team
        self.game = game

        updateDisplayedTeam(team)
    }

    func addMember(_ pokemonForm: PokemonDetailForm) {
        updateTeam { team in
            guard team.members.count < Self.maximumMemberCount else { return false }
            team.members.append(.init(pokemonForm: pokemonForm))
            return true
        }
    }

    func removeMember(_ member: TeamMember) {
        updateTeam { team in
            guard let index = team.members.firstIndex(where: { $0.internalID == member.internalID }) else { return false }
            team.members.remove(at: index)
            return true
        }
    }

    /// Reloads the displayed team when returning from a member editor.
    func refreshFromStore() {
        guard let savedTeam else { return }
        updateDisplayedTeam(savedTeam)
    }

    private var savedTeam: Team? {
        teamStore.getTeams(forGame: game).first { $0.internalID == team.internalID }
    }

    private func updateTeam(_ mutate: (inout Team) -> Bool) {
        guard var latest = savedTeam, mutate(&latest) else { return }
        teamStore.saveTeam(latest, forGame: game)
        updateDisplayedTeam(latest)
    }

    private func updateDisplayedTeam(_ latest: Team) {
        let updatedMembers = withDependencies(from: self) {
            latest.members.map { member in
                if let existing = members.first(where: { $0.teamMember.internalID == member.internalID }) {
                    existing.refresh(from: member)
                    return existing
                }
                return TeamMemberViewModel(teamMember: member, team: latest, game: game)
            }
        }

        if team != latest { team = latest }
        if members.map(ObjectIdentifier.init) != updatedMembers.map(ObjectIdentifier.init) {
            members = updatedMembers
        }
    }

}

extension TeamViewModel: @MainActor Equatable {

    public static func == (lhs: TeamViewModel, rhs: TeamViewModel) -> Bool {
        lhs.name.wrappedValue == rhs.name.wrappedValue
        && lhs.team == rhs.team
        && lhs.members == rhs.members
        && lhs.game == rhs.game
    }

}

extension TeamViewModel: @MainActor Hashable {

    public func hash(into hasher: inout Hasher) {
        hasher.combine(name.wrappedValue)
        hasher.combine(team)
        hasher.combine(members)
        hasher.combine(game)
    }

}
