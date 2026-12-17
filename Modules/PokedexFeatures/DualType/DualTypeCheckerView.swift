import ComposableArchitecture
import PokedexUI
import SwiftUI

/// One destination owns one store. The database binding can change without replacing either picker.
@MainActor
public final class DualTypeSession: ObservableObject {
    public let store: StoreOf<DualTypeChecker>
    private let catalog: Catalog

    /// The identity and query client always refer to the same catalog connection.
    private struct Reader: Sendable {
        let id: ObjectIdentifier
        let queries: PokemonReferenceQueries

        @MainActor init(_ stores: PersistenceStores) {
            let connection = stores.nativeCatalog
            id = ObjectIdentifier(connection)
            queries = PokemonReferenceQueries(reader: connection)
        }
    }

    @MainActor private final class Catalog {
        let reader: LockIsolated<Reader>
        var stores: PersistenceStores
        weak var store: StoreOf<DualTypeChecker>?

        init(_ stores: PersistenceStores) {
            self.stores = stores
            let initialReader = Reader(stores)
            reader = LockIsolated(initialReader)
        }
    }

    public init(game: Game, stores: PersistenceStores,
                navigate: @escaping @MainActor @Sendable (TypeMatch, DataStore) -> Bool) {
        let catalog = Catalog(stores)
        let reader = catalog.reader
        self.catalog = catalog
        store = Store(initialState: DualTypeChecker.State(game: game)) {
            DualTypeChecker { row, selection, generation in
                // Validate and open in one main-actor turn. A queued tap can outlive its reader.
                guard let store = catalog.store, store.generation == generation,
                      store.selection == selection, store.canNavigate, store.rows.contains(row)
                else { return .stale }
                return navigate(row, catalog.stores.pokedex) ? .opened : .missing
            }
        } withDependencies: {
            $0.typeMatches = TypeMatchClient(currentReader: {
                reader.value.queries
            })
        }
        catalog.store = store
    }

    public var readerID: ObjectIdentifier { catalog.reader.value.id }

    public func replaceStores(_ stores: PersistenceStores) {
        let replacement = Reader(stores)
        catalog.stores = stores
        guard readerID != replacement.id else { return }
        catalog.reader.setValue(replacement)
        store.send(.readerChanged)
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
        let alert = destinationAlert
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
        .alert(alert.title, isPresented: alert.isPresented) {
            Button(alert.label, role: alert.role) {}
        }
    }

    struct DestinationAlert {
        let title: LocalizedStringKey = "Couldn’t open Pokémon"
        let label: LocalizedStringKey = "OK"
        let role: ButtonRole = .cancel
        let isPresented: Binding<Bool>
    }

    var destinationAlert: DestinationAlert {
        DestinationAlert(isPresented: Binding(
            get: { store.destinationFailed },
            set: { if !$0 { store.send(.dismissDestinationError) } }
        ))
    }

    func retry() -> StoreTask { store.send(.retry) }

    func select(_ row: TypeMatch) -> StoreTask { store.send(.selected(row)) }

    /// The same section can stand alone when the effectiveness grid fills the viewport.
    public var resultsSection: some View {
        Section {
            if store.loading { ProgressView("Loading Pokémon") }
            if store.failed {
                Text("Couldn’t load Pokémon.")
                Button("Try Again") { _ = retry() }.disabled(store.loading)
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
                    Button { _ = select(row) } label: {
                        PokemonCell(match: row)
                    }
                    .buttonStyle(.plain)
                    .disabled(!store.canNavigate)
                }
            }
        } header: { SectionHeader("Pokémon") }
    }
}
