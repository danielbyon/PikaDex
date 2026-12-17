import ComposableArchitecture
import PokedexCore

public typealias TypeMatch = PokemonReferenceQueries.TypeMatch

/// Capture the current reader before starting an effect so later replacements cannot redirect it.
public struct TypeMatchClient: Sendable {
    public typealias Fetch = @Sendable (Game, PokemonType, PokemonType) async throws -> [TypeMatch]
    let snapshot: @Sendable () -> Fetch

    public init(fetch: @escaping Fetch) {
        snapshot = { fetch }
    }

    init(snapshot: @escaping @Sendable () -> Fetch) {
        self.snapshot = snapshot
    }

    public init(currentReader: @escaping @Sendable () -> PokemonReferenceQueries) {
        snapshot = {
            let reader = currentReader()
            return { try await reader.matchingForms(game: $0, primary: $1, secondary: $2) }
        }
    }
}

extension TypeMatchClient: TestDependencyKey {
    public static let testValue = Self(fetch: unimplemented("TypeMatchClient.fetch"))
}

public extension DependencyValues {
    var typeMatches: TypeMatchClient {
        get { self[TypeMatchClient.self] }
        set { self[TypeMatchClient.self] = newValue }
    }
}

@Reducer
public struct DualTypeChecker {
    public struct Selection: Equatable, Sendable {
        public var game: Game
        public var primary: PokemonType = .fire
        public var secondary: PokemonType = .flying
        /// Incremented when the catalog owner publishes a different reader, even for the same game.
        public internal(set) var readerGeneration = 0
    }

    struct NavigationContext: Equatable, Sendable {
        let selection: Selection
        let generation: Int
        let appearance: Int
    }

    @ObservableState
    public struct State: Equatable {
        public var selection: Selection
        public var rows: [TypeMatch] = []
        public var loaded: Selection?
        public var generation = 0
        var appearance = 0

        var navigationContext: NavigationContext {
            NavigationContext(selection: selection, generation: generation, appearance: appearance)
        }

        public var loading = false
        public var failed = false
        public var destinationFailed = false

        public init(game: Game) {
            selection = Selection(game: game)
        }

        public var canNavigate: Bool { loaded == selection && !loading && !failed }

        public func defense(against type: PokemonType) -> Double {
            TypeEffectiveness(primary: selection.primary, secondary: selection.secondary)
                .defense(for: type, generation: selection.game.typeEffectivenessRulesGeneration)
        }
    }

    public enum Action: Equatable, Sendable {
        case appeared, disappeared, retry, readerChanged
        case gameChanged(Game)
        case primaryChanged(PokemonType), secondaryChanged(PokemonType)
        case response(Int, [TypeMatch]?)
        case selected(TypeMatch)
        case destinationFailed, dismissDestinationError
    }

    @Dependency(\.typeMatches) private var client
    private enum CancelID { case read }
    enum NavigationOutcome { case opened, missing, stale }
    private let commit: @MainActor @Sendable (TypeMatch, NavigationContext) -> NavigationOutcome

    public init(navigate: @escaping @MainActor @Sendable (TypeMatch) -> Bool) {
        self.commit = { row, _ in navigate(row) ? .opened : .missing }
    }

    init(commit: @escaping @MainActor @Sendable (TypeMatch, NavigationContext) -> NavigationOutcome) {
        self.commit = commit
    }

    public var body: some ReducerOf<Self> {
        Reduce { state, action in
            switch action {
            case .appeared:
                guard !state.loading, !state.failed, state.loaded != state.selection else { return .none }
            case .disappeared:
                // Invalidate queued taps even when the next appearance reuses the same results.
                state.appearance += 1
                state.loading = false
                return .cancel(id: CancelID.read)
            case .retry:
                guard state.failed && !state.loading else { return .none }
            case .readerChanged:
                state.selection.readerGeneration += 1
            case let .gameChanged(game):
                guard state.selection.game != game else { return .none }
                state.selection.game = game
            case let .primaryChanged(type):
                guard state.selection.primary != type else { return .none }
                state.selection.primary = type
            case let .secondaryChanged(type):
                guard state.selection.secondary != type else { return .none }
                state.selection.secondary = type
            case let .response(generation, rows):
                guard state.loading, state.generation == generation else { return .none }
                state.loading = false
                state.failed = rows == nil
                if let rows {
                    state.rows = rows
                    state.loaded = state.selection
                }
                return .none
            case let .selected(row):
                guard state.canNavigate, state.rows.contains(row) else { return .none }
                return .run { [commit, context = state.navigationContext] send in
                    if await commit(row, context) == .missing {
                        await send(.destinationFailed)
                    }
                }
            case .destinationFailed:
                state.destinationFailed = true
                return .none
            case .dismissDestinationError:
                state.destinationFailed = false
                return .none
            }

            if action != .retry { state.failed = false }
            state.generation += 1
            state.loading = true
            return .run { [fetch = client.snapshot(), selection = state.selection, generation = state.generation] send in
                let rows = try? await fetch(selection.game, selection.primary, selection.secondary)
                guard !Task.isCancelled else { return }
                await send(.response(generation, rows))
            }
            .cancellable(id: CancelID.read, cancelInFlight: true)
        }
    }
}
