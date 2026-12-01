//
//  TeamList.swift
//  
//
//  Created by Daniel Byon on 10/26/22.
//

import PokedexUI
import SwiftUI

public struct TeamList: View {

    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.navigationStore) private var navigationStore
    let game: Game

    @State private var isShowingDeleteTeam = false
    @State private var isShowingPokepasteExport = false
    @State private var isShowingSelectGame = false
    @State private var currentDeletingTeam: TeamViewModel?
    @StateObject private var viewModel: TeamListViewModel
    private let continuity: ContentViewContinuityProbe?

    /// Creates the list model from the dependency instances that belong to this view.
    init(
        game: Game,
        dependencyContext: AppDependencyContext,
        continuity: ContentViewContinuityProbe? = nil
    ) {
        self.game = game
        self.continuity = continuity
        _viewModel = StateObject(
            wrappedValue: dependencyContext.withValues { TeamListViewModel() }
        )
    }

    private var teamGridColumns: [GridItem] {
        [GridItem(.adaptive(minimum: 288, maximum: 480))]
    }

    public var body: some View {
        content()
            .background {
                emptyState()
                    .opacity(viewModel.sections.isEmpty ? 1.0 : 0.0)
            }
            .navigationTitle("Teams")
            // Keep the compact title clear of the first padded team card.
            .navigationBarTitleDisplayMode(horizontalSizeClass == .compact ? .inline : .large)
            .toolbar {
                ToolbarItemGroup(placement: .navigationBarLeading) {
                    HomeButton()
                }
                ToolbarItemGroup(placement: .navigationBarTrailing) {
                    Button {
                        if game == .national {
                            isShowingSelectGame.toggle()
                        } else {
                            withAnimation {
                                viewModel.addNewTeam(for: game)
                            }
                        }
                    } label: {
                        Image(systemName: "plus")
                    }
                    .confirmationDialog("Add Team", isPresented: $isShowingSelectGame) {
                        selectGame()
                    }
                    .confirmationDialog(
                        "Delete Team?",
                        isPresented: $isShowingDeleteTeam,
                        presenting: currentDeletingTeam
                    ) { teamViewModel in
                        Button("Delete", role: .destructive) {
                            withAnimation {
                                viewModel.removeTeam(
                                    teamViewModel.team,
                                    for: teamViewModel.game
                                )
                            }
                        }
                        Button("Cancel", role: .cancel, action: { })
                    } message: { _ in
                        Text("This action cannot be undone.")
                    }
                }
            }
            .onAppear {
                viewModel.game = game
                reportContinuity()
            }
            .onChange(of: game) { _, newValue in
                viewModel.game = newValue
                reportContinuity()
            }
            .onChange(of: viewModel.sections) { _, _ in
                reportContinuity()
            }
            .onChange(of: horizontalSizeClass) { _, _ in
                reportContinuity()
            }
            .onOpenURL(perform: handleURL)
    }

    private func content() -> some View {
        ScrollView {
            LazyVGrid(
                columns: teamGridColumns,
                alignment: .leading,
                spacing: 24.0
            ) {
                ForEach(viewModel.sections, id: \.self) { section in
                    Section {
                        ForEach(section.teams, id: \.team.id) { team in
                            NavigationLink(value: route(for: team)) {
                                teamCell(teamViewModel: team)
                                    .background {
                                        if continuity != nil {
                                            GeometryReader { geometry in
                                                Color.clear
                                                    .onAppear {
                                                        reportCellGeometry(
                                                            team: team,
                                                            size: geometry.size,
                                                            frame: geometry.frame(in: .global)
                                                        )
                                                    }
                                                    .onChange(of: geometry.size) { _, size in
                                                        reportCellGeometry(
                                                            team: team,
                                                            size: size,
                                                            frame: geometry.frame(in: .global)
                                                        )
                                                    }
                                                    .onChange(of: geometry.frame(in: .global)) { _, frame in
                                                        reportCellGeometry(team: team, size: geometry.size, frame: frame)
                                                    }
                                            }
                                        }
                                    }
                            }
                        }
                    } header: {
                        // Only show game titles if we're showing more than one game
                        if viewModel.shouldShowSectionHeaders {
                            SectionHeader(section.game.title)
                        }
                    } footer: {
                        if viewModel.isLastSection(section) {
                            footer()
                        }
                    }
                }
            }
            .padding()
        }
    }

    @ViewBuilder
    private func footer() -> some View {
        if !viewModel.sections.isEmpty {
#if targetEnvironment(macCatalyst)
            Text("Right-click on a team for options")
                .monospacedCaption()
#else
            Text("Tap and hold on a team for options")
                .monospacedCaption()
#endif
        }
    }

    private func emptyState() -> some View {
        Text("No teams")
            .monospacedBody()
    }

    private func teamCell(teamViewModel: TeamViewModel) -> some View {
        TeamCell(team: teamViewModel.team, game: teamViewModel.game)
            .contextMenu {
                Button {
                    viewModel.exportTeam(teamViewModel.team)
                    isShowingPokepasteExport.toggle()
                } label: {
                    Label("Export PokéPaste", systemImage: "square.and.arrow.up")
                }
                Button(role: .destructive) {
                    currentDeletingTeam = teamViewModel
                    isShowingDeleteTeam.toggle()
                } label: {
                    Label("Delete", systemImage: "trash")
                }
            }
            .alert("Copied to clipboard!", isPresented: $isShowingPokepasteExport) {
                Button("Dismiss", action: { })
            } message: {
                Text("Your team has been exported to the PokéPaste format and copied to the clipboard.")
            }
    }

    private func route(for team: TeamViewModel) -> Route {
        .content(.team(
            game: team.game,
            teamID: team.team.internalID,
            viewModel: team
        ))
    }

    private func reportContinuity() {
        let teams = viewModel.sections.flatMap(\.teams)
        continuity?.onTeamListSnapshot?(
            TeamListContinuitySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                viewModelID: ObjectIdentifier(viewModel),
                game: game,
                teamIDs: teams.map { $0.team.internalID }
            )
        )
        continuity?.onTeamListActionsReady?(
            TeamListContinuityActions(
                viewModel: viewModel,
                openTeam: { teamID in
                    guard let team = teams.first(where: { $0.team.internalID == teamID }) else { return }
                    navigationStore.path.append(route(for: team))
                }
            )
        )
    }

    private func reportCellGeometry(team: TeamViewModel, size: CGSize, frame: CGRect) {
        continuity?.onTeamListCellGeometry?(
            TeamListCellGeometrySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                viewModelID: ObjectIdentifier(viewModel),
                game: game,
                teamID: team.team.internalID,
                size: size,
                frame: frame
            )
        )
    }

    @ViewBuilder
    private func selectGame() -> some View {
        ForEach(Game.selectableGames) { game in
            Button(game.title) {
                withAnimation {
                    viewModel.addNewTeam(for: game)
                }
            }
        }
        Button("Cancel", role: .cancel) { }
    }

    private func handleURL(url: URL) {
        debugPrint("TeamList URL received: \(url)")
    }

}

/// Describes the mounted team list without keeping its model alive.
struct TeamListContinuitySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let viewModelID: ObjectIdentifier
    let game: Game
    let teamIDs: [UUID]
}

/// Gives a hosted test access to the routes used by the visible team links.
struct TeamListContinuityActions {
    let viewModel: TeamListViewModel
    let openTeam: (UUID) -> Void
}

/// Reports the measured bounds of a rendered team link.
struct TeamListCellGeometrySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let viewModelID: ObjectIdentifier
    let game: Game
    let teamID: UUID
    let size: CGSize
    let frame: CGRect
}

#if DEBUG
struct TeamList_Previews: PreviewProvider {
    static var previews: some View {
        PreviewDependencyRoot { dependencies in
            TeamList(game: .sword, dependencyContext: dependencies)
        }
    }
}
#endif
