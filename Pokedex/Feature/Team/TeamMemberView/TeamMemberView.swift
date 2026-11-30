//
//  TeamMemberView.swift
//  
//
//  Created by Daniel Byon on 10/30/22.
//

import PokedexUI
import SwiftUI

public struct TeamMemberView: View {

    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @ObservedObject var viewModel: TeamMemberViewModel
    @State private var isShowingEditMode = false
    var continuity: ContentViewContinuityProbe? = nil

    public var body: some View {
        List {
            Section {
                NavigationLink(value: Route.content(.pokemonDetailForm(viewModel.pokemonForm, pokedex: .national))) {
                    TeamMemberCell(viewModel: viewModel)
                }
            }

            Section {
                if let ability = viewModel.ability {
                    NavigationLink(value: Route.content(.ability(
                        ability,
                        game: viewModel.teamMember.game,
                        pokedex: .national
                    ))) {
                        Text(ability.name)
                    }
                } else {
                    Text("No ability selected")
                }
            } header: {
                SectionHeader("Ability")
            }

            Section {
                if viewModel.moves.isEmpty {
                    Text("No moves")
                } else {
                    ForEach(viewModel.moves, id: \.self) { move in
                        NavigationLink(value: Route.content(.move(move))) {
                            Text(move.name)
                        }
                    }
                }
            } header: {
                SectionHeader("Moves")
            }
        }
        .navigationTitle(viewModel.pokemonForm.name)
        .listStyle(.grouped)
        .toolbar {
            ToolbarItemGroup(placement: .navigationBarLeading) {
                HomeButton()
            }
            ToolbarItemGroup(placement: .primaryAction) {
                Button("Edit") {
                    isShowingEditMode = true
                }
            }
        }
        .navigationDestination(isPresented: $isShowingEditMode) {
            TeamMemberEditor(viewModel: viewModel)
                .onAppear {
                    continuity?.onTeamMemberEditorVisibility?(true)
                }
                .onDisappear {
                    continuity?.onTeamMemberEditorVisibility?(false)
                }
        }
        .onAppear {
            reportContinuity()
            continuity?.onTeamMemberActionsReady?(
                TeamMemberContinuityActions(
                    viewModel: viewModel,
                    presentEditor: {
                        isShowingEditMode = true
                    },
                    setNickname: { nickname in
                        viewModel.teamMember.nickname = nickname
                    },
                    setLevel: { level in
                        viewModel.level = level
                    }
                )
            )
        }
        .onChange(of: horizontalSizeClass) { _, _ in
            reportContinuity()
        }
        .onChange(of: isShowingEditMode) { _, _ in
            reportContinuity()
        }
        .onChange(of: viewModel.teamMember.nickname) { _, _ in
            reportContinuity()
        }
        .onChange(of: viewModel.level) { _, _ in
            reportContinuity()
        }
    }

    private func reportContinuity() {
        continuity?.onTeamMemberSnapshot?(
            TeamMemberContinuitySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                viewModelID: ObjectIdentifier(viewModel),
                memberID: viewModel.teamMember.internalID,
                game: viewModel.game,
                pokemonName: viewModel.teamMember.pokemon,
                formName: viewModel.teamMember.formName,
                nickname: viewModel.teamMember.nickname,
                level: viewModel.level,
                isEditorPresented: isShowingEditMode
            )
        )
    }

}

struct TeamMemberContinuitySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let viewModelID: ObjectIdentifier
    let memberID: UUID
    let game: Game
    let pokemonName: String
    let formName: String
    let nickname: String
    let level: Double
    let isEditorPresented: Bool
}

struct TeamMemberContinuityActions {
    let viewModel: TeamMemberViewModel
    let presentEditor: () -> Void
    let setNickname: (String) -> Void
    let setLevel: (Double) -> Void
}

#if DEBUG
struct TeamMemberView_Previews: PreviewProvider {
    static var previews: some View {
        PreviewDependencyRoot {
            TeamMemberView(
                viewModel: .init(
                    teamMember: Team.stub1.members[0],
                    team: .stub1
                )
            )
        }
    }
}
#endif
