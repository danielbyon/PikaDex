//
//  BattleAssistant.swift
//  
//
//  Created by Daniel Byon on 10/23/22.
//

import PokedexCore
import PokedexUI
import SwiftUI

public struct BattleAssistant: View {

    let game: Game
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    @StateObject private var viewModel: BattleAssistantViewModel
    private let continuity: ContentViewContinuityProbe?

    init(game: Game) {
        self.init(game: game, userDefaults: .appGroup, continuity: nil)
    }

    init(game: Game, userDefaults: UserDefaults, continuity: ContentViewContinuityProbe?) {
        self.game = game
        self.continuity = continuity
        _viewModel = StateObject(wrappedValue: BattleAssistantViewModel(userDefaults: userDefaults))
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
                    level: Int(viewModel.level)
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
            viewModel.onAppear(game: game)
            reportContinuity()
            continuity?.onBattleAssistantActionsReady?(
                BattleAssistantContinuityActions(
                    viewModel: viewModel,
                    setPokemonForm: { viewModel.pokemonForm = $0 },
                    setLevel: { viewModel.level = $0 }
                )
            )
        }
        .onChange(of: horizontalSizeClass) { _, _ in
            reportContinuity()
        }
        .onChange(of: viewModel.level) { _, _ in
            reportContinuity()
        }
        .onChange(of: viewModel.pokemonForm?.pokemonName) { _, _ in
            reportContinuity()
        }
        .onChange(of: viewModel.pokemonForm?.formIndex) { _, _ in
            reportContinuity()
        }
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
