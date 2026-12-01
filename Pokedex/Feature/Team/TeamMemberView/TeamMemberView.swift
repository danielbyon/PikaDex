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
        let pokemonForm = viewModel.pokemonFormLookup.form

        List {
            Section {
                if let pokemonForm {
                    NavigationLink(value: Route.content(.pokemonDetailForm(pokemonForm, pokedex: .national))) {
                        TeamMemberCell(viewModel: viewModel)
                    }
                } else {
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
        .navigationTitle(pokemonForm?.name ?? viewModel.teamMember.pokemon)
        .listStyle(.grouped)
        .toolbar {
            ToolbarItemGroup(placement: .navigationBarLeading) {
                HomeButton()
            }
            ToolbarItemGroup(placement: .primaryAction) {
                Button("Edit") {
                    presentEditor()
                }
            }
        }
        .navigationDestination(isPresented: $isShowingEditMode) {
            TeamMemberEditor(viewModel: viewModel, continuity: continuity)
                .onAppear {
                    continuity?.onTeamMemberEditorVisibility?(true)
                }
                .onDisappear {
                    continuity?.onTeamMemberEditorVisibility?(false)
                }
        }
        .onAppear {
            reportContinuity()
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
        continuity?.onTeamMemberActionsReady?(
            TeamMemberContinuityActions(
                viewModel: viewModel,
                presentEditor: presentEditor,
                dismissEditor: dismissEditor
            )
        )
    }

    private func presentEditor() {
        isShowingEditMode = true
    }

    private func dismissEditor() {
        isShowingEditMode = false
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
    let dismissEditor: () -> Void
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
