//
//  DualTypeChecker.swift
//  
//
//  Created by Daniel Byon on 10/22/22.
//

import PokedexUI
import SwiftUI

public struct DualTypeChecker: View {

    let game: Game
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass

    @Query private var pokemonForms: QueryResults<PokemonDetailForm>
    @State private var firstType: PokemonType = .fire
    @State private var secondType: PokemonType = .flying
    var continuity: ContentViewContinuityProbe? = nil

    private var types: [PokemonType] { PokemonType.allCases.sorted() }

    public var body: some View {
        Form {
            Section {
                TypeSelector(title: "First Type", selectedType: $firstType)
                    .accessibilityIdentifier("dual-type.first")
                TypeSelector(title: "Second Type", selectedType: $secondType)
                    .accessibilityIdentifier("dual-type.second")
            }

            Section {
                PokemonTypeEffectiveness(
                    primaryType: firstType,
                    secondaryType: secondType,
                    kind: .defense,
                    game: game
                )
            } header: {
                SectionHeader("Type Effectiveness")
            }

            Section {
                DualTypePokemonForms(
                    firstType: firstType,
                    secondType: secondType,
                    game: game,
                    pokemonForms: pokemonForms
                )
            } header: {
                SectionHeader("Pokemon")
            }
        }
        .navigationTitle("Dual Type Checker")
        .toolbar {
            ToolbarItemGroup(placement: .navigationBarLeading) {
                HomeButton()
            }
        }
        .onAppear {
            $pokemonForms.wrappedValue = .init(
                firstType: firstType,
                secondType: secondType,
                game: game
            )
            reportContinuity()
            continuity?.onDualTypeActionsReady?(
                DualTypeContinuityActions(
                    setFirstType: { firstType = $0 },
                    setSecondType: { secondType = $0 }
                )
            )
        }
        .onChange(of: firstType) { _, newType in
            updateFilter(forType: newType)
            reportContinuity()
        }
        .onChange(of: secondType) { _, newType in
            updateFilter(forType: newType)
            reportContinuity()
        }
        .onChange(of: horizontalSizeClass) { _, _ in
            reportContinuity()
        }
    }

    private func reportContinuity() {
        continuity?.onDualTypeSnapshot?(
            DualTypeContinuitySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                firstType: firstType,
                secondType: secondType
            )
        )
    }

    private func updateFilter(forType type: PokemonType) {
        $pokemonForms.wrappedValue = .init(
            firstType: firstType,
            secondType: secondType,
            game: game
        )
    }

}

struct DualTypeContinuitySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let firstType: PokemonType
    let secondType: PokemonType
}

struct DualTypeContinuityActions {
    let setFirstType: (PokemonType) -> Void
    let setSecondType: (PokemonType) -> Void
}

struct DualTypeChecker_Previews: PreviewProvider {
    static var previews: some View {
        DualTypeChecker(game: .sword)
    }
}
