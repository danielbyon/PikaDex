//
//  BattleAssistant.swift
//  
//
//  Created by Daniel Byon on 10/23/22.
//

@_spi(QueryEvaluationTesting) import PokedexCore
import PokedexUI
import SwiftUI

public struct BattleAssistant: View {

    let game: Game
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    @StateObject private var viewModel: BattleAssistantViewModel
    @Query private var learnsetEntries: QueryResults<LearnsetEntry>
    private let continuity: ContentViewContinuityProbe?

    init(game: Game) {
        self.init(game: game, userDefaults: .appGroup, continuity: nil, dataStore: nil)
    }

    init(game: Game, userDefaults: UserDefaults, continuity: ContentViewContinuityProbe?) {
        self.init(game: game, userDefaults: userDefaults, continuity: continuity, dataStore: nil)
    }

    init(
        game: Game,
        userDefaults: UserDefaults,
        continuity: ContentViewContinuityProbe?,
        dataStore: DataStore?
    ) {
        self.game = game
        self.continuity = continuity
        _viewModel = StateObject(wrappedValue: BattleAssistantViewModel(userDefaults: userDefaults))
        _learnsetEntries = Query(dataStore: dataStore)
    }

    public var body: some View {
        List {
            Section {
                NavigationLink(value: Route.battleAssistant(.selectPokemon(
                    game,
                    onSelect: {
                        viewModel.pokemonForm = $0
                    }
                ))) {
                    if let pokemonForm = viewModel.pokemonForm {
                        PokemonCell(pokemonForm: pokemonForm)
                    } else {
                        Text("Select Pokémon")
                            .monospacedBody()
                    }
                }

                if viewModel.pokemonForm != nil {
                    LevelSlider(level: $viewModel.level)
                }
            } header: {
                SectionHeader("Pokémon")
            }

            if let pokemonForm = viewModel.pokemonForm {
                BattleAssistantDetail(
                    pokemonForm: pokemonForm,
                    entries: learnsetEntries
                )
            } else {
                Text("Select a Pokémon and level to view helpful info when battling.")
                    .monospacedBody()
            }
        }
        .listStyle(.grouped)
        .navigationTitle("Battle Assistant")
        .toolbar {
            ToolbarItemGroup(placement: .navigationBarLeading) {
                HomeButton()
            }
        }
        .onAppear {
            installLearnsetObservation()
            viewModel.onAppear(game: game)
            refreshLearnsetQuery()
            reportContinuity()
            reportMountedLearnsetSnapshot()
            continuity?.onBattleAssistantActionsReady?(
                BattleAssistantContinuityActions(
                    viewModel: viewModel,
                    setPokemonForm: { viewModel.pokemonForm = $0 },
                    setLevel: { viewModel.level = $0 }
                )
            )
        }
        .onDisappear {
            _learnsetEntries.evaluationDidChange = nil
        }
        .onChange(of: continuity?.identity) { _, _ in
            installLearnsetObservation()
        }
        .onChange(of: horizontalSizeClass) { _, _ in
            reportContinuity()
        }
        .onChange(of: viewModel.level) { _, _ in
            refreshLearnsetQuery()
            reportContinuity()
        }
        .onChange(of: viewModel.pokemonForm?.pokemonName) { _, _ in
            refreshLearnsetQuery()
            reportContinuity()
        }
        .onChange(of: viewModel.pokemonForm?.formIndex) { _, _ in
            refreshLearnsetQuery()
            reportContinuity()
        }
        .onChange(of: viewModel.pokemonForm?.game.rawValue) { _, _ in
            refreshLearnsetQuery()
            reportContinuity()
        }
        .onChange(of: learnsetQueryGeneration) { _, _ in
            reportMountedLearnsetSnapshot()
        }
    }

    private var learnsetQueryGeneration: Int {
        _learnsetEntries.evaluationSnapshot.generation
    }

    private func installLearnsetObservation() {
        guard let callback = continuity?.onBattleAssistantLearnsetSnapshot else {
            _learnsetEntries.evaluationDidChange = nil
            return
        }
        _learnsetEntries.evaluationDidChange = { snapshot in
            callback(
                BattleAssistantLearnsetSnapshot(
                    recordedAt: Date().timeIntervalSince1970,
                    observerIdentifier: snapshot.observerIdentifier,
                    generation: snapshot.generation,
                    appliedFilter: snapshot.appliedFilter,
                    mountedViewLevel: nil,
                    controllerIdentifier: snapshot.controllerIdentifier,
                    dataStoreIdentifier: snapshot.dataStoreIdentifier,
                    state: snapshot.state,
                    underlyingErrorDescription: snapshot.underlyingErrorDescription,
                    moveNames: snapshot.results.map(\.move.name)
                )
            )
        }
    }

    private func refreshLearnsetQuery() {
        guard let pokemonForm = viewModel.pokemonForm else {
            $learnsetEntries.wrappedValue = .default
            return
        }
        $learnsetEntries.wrappedValue = .level(
            pokemonForm: pokemonForm,
            maxLevel: Int(viewModel.level)
        )
    }

    private func reportMountedLearnsetSnapshot() {
        guard let pokemonForm = viewModel.pokemonForm,
              let callback = continuity?.onBattleAssistantLearnsetSnapshot
        else { return }

        let snapshot = _learnsetEntries.evaluationSnapshot
        let expectedFilter = LearnsetEntryFilter.level(
            pokemonForm: pokemonForm,
            maxLevel: Int(viewModel.level)
        )
        guard snapshot.appliedFilter == expectedFilter else { return }

        callback(
            BattleAssistantLearnsetSnapshot(
                recordedAt: Date().timeIntervalSince1970,
                observerIdentifier: snapshot.observerIdentifier,
                generation: snapshot.generation,
                appliedFilter: snapshot.appliedFilter,
                mountedViewLevel: Int(viewModel.level),
                controllerIdentifier: snapshot.controllerIdentifier,
                dataStoreIdentifier: snapshot.dataStoreIdentifier,
                state: snapshot.state,
                underlyingErrorDescription: snapshot.underlyingErrorDescription,
                moveNames: learnsetEntries.map(\.move.name)
            )
        )
    }

    private func reportContinuity() {
        continuity?.onBattleAssistantSnapshot?(
            BattleAssistantContinuitySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                viewModelID: ObjectIdentifier(viewModel),
                game: viewModel.game,
                level: viewModel.level,
                pokemonName: viewModel.pokemonForm?.pokemonName,
                formIndex: viewModel.pokemonForm?.formIndex
            )
        )
    }

}

struct BattleAssistantContinuitySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let viewModelID: ObjectIdentifier
    let game: Game
    let level: Double
    let pokemonName: String?
    let formIndex: Int?
}

/// Records the applied learnset query and rows rendered by the mounted assistant.
struct BattleAssistantLearnsetSnapshot {
    let recordedAt: TimeInterval
    let observerIdentifier: ObjectIdentifier
    let generation: Int
    let appliedFilter: LearnsetEntryFilter?
    let mountedViewLevel: Int?
    let controllerIdentifier: ObjectIdentifier?
    let dataStoreIdentifier: ObjectIdentifier?
    let state: QueryState
    let underlyingErrorDescription: String?
    let moveNames: [String]
}

/// Exposes the mounted assistant's selection and level controls to the continuity probe.
struct BattleAssistantContinuityActions {
    let viewModel: BattleAssistantViewModel
    let setPokemonForm: (PokemonDetailForm) -> Void
    let setLevel: (Double) -> Void
}

struct BattleAssistant_Previews: PreviewProvider {
    static var previews: some View {
        BattleAssistant(game: .sword)
    }
}
