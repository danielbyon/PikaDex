//
//  TeamView.swift
//  
//
//  Created by Daniel Byon on 10/26/22.
//

import Dependencies
import PokedexUI
import SwiftUI

public struct TeamView: View {

    // MARK: Properties

    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.navigationStore) private var navigationStore
    @Dependency(\.pokedexDataStore) var dataStore
    @ObservedObject var viewModel: TeamViewModel
    var continuity: ContentViewContinuityProbe? = nil
    @State private var currentDeletingMember: TeamMember?
    @State private var isShowingDeleteMember = false

    private var memberGridColumns: [GridItem] {
        [GridItem(.adaptive(minimum: 288, maximum: 520))]
    }
    
    public var body: some View {
        content(team: viewModel.team)
            .navigationTitle(viewModel.team.name)
            .toolbar {
                ToolbarItemGroup(placement: .navigationBarLeading) {
                    HomeButton()
                }
            }
            .onAppear {
                viewModel.refreshFromStore()
                reportContinuity()
            }
            .onChange(of: horizontalSizeClass) { _, _ in
                reportContinuity()
            }
            .onChange(of: viewModel.team) { _, _ in
                reportContinuity()
            }
    }

    // MARK: Private Functions

    @ViewBuilder
    private func content(team: Team) -> some View {
        ScrollView {
            LazyVGrid(
                columns: memberGridColumns,
                alignment: .leading,
                spacing: 24.0
            ) {
                Section {
                    Card {
                        TextField("Name", text: viewModel.name)
                            .monospacedBody()
                    }
                }

                Section {
                    ForEach(viewModel.members, id: \.teamMember.id) { member in
                        NavigationLink(value: route(for: member)) {
                            teamMemberCell(member: member)
                                .background {
                                    if continuity != nil {
                                        GeometryReader { geometry in
                                            Color.clear
                                                .onAppear {
                                                    reportCellGeometry(
                                                        member: member,
                                                        size: geometry.size,
                                                        frame: geometry.frame(in: .global)
                                                    )
                                                }
                                                .onChange(of: geometry.size) { _, size in
                                                    reportCellGeometry(
                                                        member: member,
                                                        size: size,
                                                        frame: geometry.frame(in: .global)
                                                    )
                                                }
                                                .onChange(of: geometry.frame(in: .global)) { _, frame in
                                                    reportCellGeometry(member: member, size: geometry.size, frame: frame)
                                                }
                                        }
                                    }
                                }
                        }
                    }

                    if viewModel.canAddMembers {
                        NavigationLink(value: Route.battleAssistant(.selectPokemon(
                            viewModel.game,
                            onSelect: viewModel.addMember
                        ))) {
                            Card {
                                Label("Add Team Member", systemImage: "plus")
                            }
                        }
                    }
                } footer: {
                    footer(team: team)
                }
            }
            .padding()
        }
    }

    @ViewBuilder
    private func footer(team: Team) -> some View {
        if !team.members.isEmpty {
#if targetEnvironment(macCatalyst)
            Text("Right-click on a Pokémon for options")
                .monospacedCaption()
#else
            Text("Tap and hold on a Pokémon for options")
                .monospacedCaption()
#endif
        }
    }

    private func teamMemberCell(member: TeamMemberViewModel) -> some View {
        ZStack(alignment: .topTrailing) {
            TeamMemberCell(viewModel: member)
                .contextMenu {
                    Button(role: .destructive) {
                        currentDeletingMember = member.teamMember
                        isShowingDeleteMember.toggle()
                    } label: {
                        Label("Delete", systemImage: "trash")
                    }
                }
                .confirmationDialog(
                    "Delete team member?",
                    isPresented: $isShowingDeleteMember,
                    presenting: currentDeletingMember
                ) { member in
                    Button("Delete", role: .destructive) {
                        withAnimation {
                            viewModel.removeMember(member)
                        }
                    }
                }
        }
    }

    private func route(for member: TeamMemberViewModel) -> Route {
        .content(.teamMember(
            game: viewModel.game,
            teamID: viewModel.team.internalID,
            memberID: member.teamMember.internalID,
            viewModel: member
        ))
    }

    private func reportContinuity() {
        continuity?.onTeamViewSnapshot?(
            TeamViewContinuitySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                viewModelID: ObjectIdentifier(viewModel),
                game: viewModel.game,
                teamID: viewModel.team.internalID,
                memberIDs: viewModel.members.map { $0.teamMember.internalID }
            )
        )
        continuity?.onTeamViewActionsReady?(
            TeamViewContinuityActions(
                viewModel: viewModel,
                openMember: { memberID in
                    guard let member = viewModel.members.first(where: { $0.teamMember.internalID == memberID }) else { return }
                    navigationStore.path.append(route(for: member))
                }
            )
        )
    }

    private func reportCellGeometry(member: TeamMemberViewModel, size: CGSize, frame: CGRect) {
        continuity?.onTeamViewCellGeometry?(
            TeamViewCellGeometrySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                viewModelID: ObjectIdentifier(viewModel),
                game: viewModel.game,
                teamID: viewModel.team.internalID,
                memberID: member.teamMember.internalID,
                size: size,
                frame: frame
            )
        )
    }

}

/// Describes the mounted team destination and its member routes.
struct TeamViewContinuitySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let viewModelID: ObjectIdentifier
    let game: Game
    let teamID: UUID
    let memberIDs: [UUID]
}

/// Gives a hosted test access to the routes used by visible member links.
struct TeamViewContinuityActions {
    let viewModel: TeamViewModel
    let openMember: (UUID) -> Void
}

/// Reports the measured bounds of a rendered team-member link.
struct TeamViewCellGeometrySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let viewModelID: ObjectIdentifier
    let game: Game
    let teamID: UUID
    let memberID: UUID
    let size: CGSize
    let frame: CGRect
}

#if DEBUG
struct TeamView_Previews: PreviewProvider {
    static var previews: some View {
        PreviewDependencyRoot { context in
            let team = Team.stub1
            context.teamStore.saveTeam(team, forGame: .sword)
            return TeamView(
                viewModel: .init(team: team, game: .sword)
            )
        }
    }
}
#endif
