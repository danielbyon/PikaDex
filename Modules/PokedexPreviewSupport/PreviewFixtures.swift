import PokedexFeatures
import PokedexUI
import SwiftUI

/// Each view starts with its own store. Static examples have no catalog reader.
@MainActor
public enum CheckerFixture {
    case fireFlying, waterGround, earlierGeneration, modernGeneration, equalTypes
    case loading, initialFailure, retainedFailure, destinationFailure

    private struct UnexpectedRead: Error {}

    private func form(_ name: String, ordinal: Int) -> TypeMatch {
        TypeMatch(game: .sword, speciesIndex: 423, ordinal: ordinal, number: 423,
                  pokemonName: "Gastrodon", formName: name, primary: .water, secondary: .ground)
    }

    private var checker: DualTypeCheckerView {
        var state = DualTypeChecker.State(game: .sword)
        switch self {
        case .fireFlying, .destinationFailure, .retainedFailure:
            state.rows = [TypeMatch(game: .sword, speciesIndex: 6, ordinal: 0, number: 6,
                                    pokemonName: "Charizard", formName: "Charizard", primary: .fire, secondary: .flying)]
            state.loaded = state.selection
            state.destinationFailed = self == .destinationFailure
            if self == .retainedFailure {
                state.selection.primary = .water
                state.failed = true
            }
        case .waterGround:
            state.selection.primary = .water
            state.selection.secondary = .ground
            state.rows = [form("West Sea Form", ordinal: 0), form("East Sea Form", ordinal: 1)]
            state.loaded = state.selection
        case .earlierGeneration, .modernGeneration:
            state.selection.game = self == .earlierGeneration ? .black : .sword
            state.selection.primary = .steel
            state.selection.secondary = .flying
            state.loaded = state.selection
        case .equalTypes:
            state.selection.secondary = .fire
            state.loaded = state.selection
        case .loading:
            state.loading = true
        case .initialFailure:
            state.failed = true
        }
        return DualTypeCheckerView(initialState: state, client: TypeMatchClient(fetch: { _, _, _ in
            throw UnexpectedRead()
        })) { _ in false }
    }

    public var screen: some View {
        checker
            .navigationStore(NavigationStore())
            .transaction { $0.disablesAnimations = true }
    }

    /// Show rows that would otherwise fall below the effectiveness grid.
    public var results: some View {
        Form { checker.resultsSection }
            .transaction { $0.disablesAnimations = true }
    }
}
