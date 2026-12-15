import ComposableArchitecture
import PokedexUI
import SwiftUI

/// One destination owns one store. The database binding can change without replacing either picker.
@MainActor
public final class DualTypeSession: ObservableObject {
    public let store: StoreOf<DualTypeChecker>
    private let catalog: Catalog

    @MainActor private final class Catalog {
        let queries: LockIsolated<PokemonReferenceQueries>
        var stores: PersistenceStores

        init(_ stores: PersistenceStores) {
            self.stores = stores
            let reader = PokemonReferenceQueries(reader: stores.nativeCatalog)
            queries = LockIsolated(reader)
        }
    }

    public init(game: Game, stores: PersistenceStores,
                navigate: @escaping @MainActor @Sendable (TypeMatch, DataStore) -> Bool) {
        let catalog = Catalog(stores)
        let queries = catalog.queries
        self.catalog = catalog
        store = Store(initialState: DualTypeChecker.State(game: game)) {
            DualTypeChecker { row in navigate(row, catalog.stores.pokedex) }
        } withDependencies: {
            $0.typeMatches = TypeMatchClient(currentReader: {
                queries.value
            })
        }
    }

    public func replaceStores(_ stores: PersistenceStores) {
        let changed = ObjectIdentifier(catalog.stores.nativeCatalog) != ObjectIdentifier(stores.nativeCatalog)
        catalog.stores = stores
        let reader = PokemonReferenceQueries(reader: stores.nativeCatalog)
        catalog.queries.setValue(reader)
        if changed { store.send(.readerChanged) }
    }

    public var selection: DualTypeChecker.Selection { store.selection }

    public var firstType: Binding<PokemonType> {
        Binding(get: { self.store.selection.primary }, set: { self.store.send(.primaryChanged($0)) })
    }

    public var secondType: Binding<PokemonType> {
        Binding(get: { self.store.selection.secondary }, set: { self.store.send(.secondaryChanged($0)) })
    }

    public func updateGame(_ game: Game) { store.send(.gameChanged(game)) }
}

public struct DualTypeCheckerView: View {
    @Bindable private var store: StoreOf<DualTypeChecker>
    private let firstType: Binding<PokemonType>
    private let secondType: Binding<PokemonType>

    public init(session: DualTypeSession) {
        store = session.store
        firstType = session.firstType
        secondType = session.secondType
    }

    /// Embed a checker with explicit state, catalog access and destination handling.
    public init(initialState: DualTypeChecker.State, client: TypeMatchClient,
                navigate: @escaping @MainActor @Sendable (TypeMatch) -> Bool) {
        self.init(store: Store(initialState: initialState) {
            DualTypeChecker(navigate: navigate)
        } withDependencies: {
            $0.typeMatches = client
        })
    }

    public init(store: StoreOf<DualTypeChecker>) {
        self.store = store
        firstType = Binding(get: { store.selection.primary }, set: { store.send(.primaryChanged($0)) })
        secondType = Binding(get: { store.selection.secondary }, set: { store.send(.secondaryChanged($0)) })
    }

    public var body: some View {
        Form {
            Section {
                TypeSelector(title: "First Type", selectedType: firstType)
                    .accessibilityIdentifier("dual-type.first")
                TypeSelector(title: "Second Type", selectedType: secondType)
                    .accessibilityIdentifier("dual-type.second")
            }
            Section {
                PokemonTypeEffectiveness(primaryType: store.selection.primary,
                                         secondaryType: store.selection.secondary,
                                         kind: .defense, game: store.selection.game)
            } header: { SectionHeader("Type Effectiveness") }
            resultsSection
        }
        .navigationTitle("Dual Type Checker")
        .toolbar { ToolbarItem(placement: .navigationBarLeading) { HomeButton() } }
        .onAppear { store.send(.appeared) }
        .onDisappear { store.send(.disappeared) }
        .alert("Couldn’t open Pokémon", isPresented: Binding(
            get: { store.destinationFailed },
            set: { if !$0 { store.send(.dismissDestinationError) } }
        )) { Button("OK", role: .cancel) {} }
    }

    /// The same section can stand alone when the effectiveness grid fills the viewport.
    public var resultsSection: some View {
        Section {
            if store.loading { ProgressView("Loading Pokémon") }
            if store.failed {
                Text("Couldn’t load Pokémon.")
                Button("Try Again") { store.send(.retry) }.disabled(store.loading)
            }
            if let loaded = store.loaded {
                if loaded != store.selection {
                    Text("Previous results for \(loaded.primary.rawValue) and \(loaded.secondary.rawValue) in Pokémon \(loaded.game.title).")
                }
                if store.rows.isEmpty {
                    Text("No Pokémon with types \(loaded.primary.rawValue) and \(loaded.secondary.rawValue) in Pokémon \(loaded.game.title).")
                        .monospacedBody()
                }
                ForEach(store.rows, id: \.self) { row in
                    Button { store.send(.selected(row)) } label: {
                        PokemonCell(match: row)
                    }
                    .buttonStyle(.plain)
                    .disabled(!store.canNavigate)
                }
            }
        } header: { SectionHeader("Pokémon") }
    }
}
