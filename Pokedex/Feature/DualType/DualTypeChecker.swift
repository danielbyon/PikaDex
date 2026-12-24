import PokedexUI
import PokedexFeatures
import SwiftUI

/// Preserve the feature store across layout changes and detail navigation.
struct DualTypeChecker: View {
    let game: Game
    let stores: PersistenceStores
    #if DEBUG && targetEnvironment(simulator)
    private var continuity: ContentViewContinuityProbe?
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    #endif
    @StateObject private var session: DualTypeSession

    init(game: Game, stores: PersistenceStores, navigation: NavigationStore) {
        self.game = game
        self.stores = stores
        _session = StateObject(wrappedValue: DualTypeSession(game: game, stores: stores) { row, catalog in
            Self.open(row, in: catalog, navigation: navigation)
        })
    }

    static func open(_ row: PokemonReferenceQueries.TypeMatch, in catalog: DataStore,
                     navigation: NavigationStore) -> Bool {
        guard let form = try? catalog.resolveDetailForm(for: row) else { return false }
        navigation.path.append(Route.content(.pokemonDetailForm(form, pokedex: .national)))
        return true
    }

    var body: some View {
        DualTypeCheckerView(session: session)
            #if DEBUG && targetEnvironment(simulator)
            .onAppear {
                reportContinuity()
                continuity?.onDualTypeActionsReady?(DualTypeContinuityActions(
                    setFirstType: { session.firstType.wrappedValue = $0 },
                    setSecondType: { session.secondType.wrappedValue = $0 },
                    readSnapshot: { [weak mountedSession = session] in
                        guard let store = mountedSession?.store else { return nil }
                        return DualTypeReadSnapshot(
                            storeID: ObjectIdentifier(store),
                            game: store.selection.game,
                            firstType: store.selection.primary,
                            secondType: store.selection.secondary,
                            readGeneration: store.generation,
                            loading: store.loading,
                            failed: store.failed,
                            loadedGame: store.loaded?.game,
                            loadedSelectionMatches: store.loaded == store.selection,
                            rowCount: store.rows.count,
                            canNavigate: store.canNavigate
                        )
                    }
                ))
            }
            #endif
            .onChange(of: ObjectIdentifier(stores)) { _, _ in session.replaceStores(stores) }
            .onChange(of: game) { _, value in session.updateGame(value) }
            #if DEBUG && targetEnvironment(simulator)
            .onChange(of: continuity == nil ? nil : session.store.loaded) { _, _ in reportContinuity() }
            .onChange(of: session.selection) { _, _ in reportContinuity() }
            .onChange(of: horizontalSizeClass) { _, _ in reportContinuity() }
            #endif
    }

    #if DEBUG && targetEnvironment(simulator)
    /// Attach the mounted test's callbacks before SwiftUI installs the session.
    func observingContinuity(_ probe: ContentViewContinuityProbe?) -> Self {
        var view = self
        view.continuity = probe
        return view
    }

    private func reportContinuity() {
        continuity?.onDualTypeSnapshot?(DualTypeContinuitySnapshot(
            generation: continuity?.transitionGeneration() ?? 0,
            horizontalSizeClass: horizontalSizeClass,
            storeID: ObjectIdentifier(session.store),
            readerID: session.readerID,
            readerGeneration: session.selection.readerGeneration,
            game: session.selection.game,
            loadedGame: session.store.loaded?.game,
            rows: session.store.rows,
            canNavigate: session.store.canNavigate,
            destinationFailed: session.store.destinationFailed,
            firstType: session.selection.primary,
            secondType: session.selection.secondary
        ))
    }
    #endif
}

#if DEBUG && targetEnvironment(simulator)
struct DualTypeContinuitySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let storeID: ObjectIdentifier
    let readerID: ObjectIdentifier
    let readerGeneration: Int
    let game: Game
    let loadedGame: Game?
    let rows: [PokemonReferenceQueries.TypeMatch]
    let canNavigate: Bool
    let destinationFailed: Bool
    let firstType: PokemonType
    let secondType: PokemonType
}

struct DualTypeContinuityActions {
    let setFirstType: (PokemonType) -> Void
    let setSecondType: (PokemonType) -> Void
    let readSnapshot: @MainActor () -> DualTypeReadSnapshot?
}

struct DualTypeReadSnapshot {
    let storeID: ObjectIdentifier
    let game: Game
    let firstType: PokemonType
    let secondType: PokemonType
    let readGeneration: Int
    let loading: Bool
    let failed: Bool
    let loadedGame: Game?
    let loadedSelectionMatches: Bool
    let rowCount: Int
    let canNavigate: Bool
}
#endif
