import ComposableArchitecture
import PokedexCore

/// A catalog form matching the selected pair of types.
public typealias TypeMatch = PokemonReferenceQueries.TypeMatch

/// Capture the current reader before starting an effect so later replacements cannot redirect it.
public struct TypeMatchClient: Sendable {
  /// Reads matching forms for a game and two elemental types.
  public typealias Fetch = @Sendable (Game, PokemonType, PokemonType) async throws -> [TypeMatch]
  let snapshot: @Sendable () -> Fetch

  /// Uses a fixed lookup function for all requests.
  public init(fetch: @escaping Fetch) { snapshot = { fetch } }

  init(snapshot: @escaping @Sendable () -> Fetch) { self.snapshot = snapshot }

  /// Resolves the active catalog reader when starting a lookup.
  public init(currentReader: @escaping @Sendable () -> PokemonReferenceQueries) {
    snapshot = {
      let reader = currentReader()
      return { try await reader.matchingForms(game: $0, primary: $1, secondary: $2) }
    }
  }
}

extension TypeMatchClient: TestDependencyKey {
  /// Client that reports unexpected lookups in tests.
  public static let testValue = Self(fetch: unimplemented("TypeMatchClient.fetch"))
}

extension DependencyValues {
  /// Dependency used to load forms for the selected types.
  public var typeMatches: TypeMatchClient {
    get { self[TypeMatchClient.self] }
    set { self[TypeMatchClient.self] = newValue }
  }
}

/// Coordinates type selection, matching forms and detail navigation.
@Reducer
public struct DualTypeChecker {
  /// The game and ordered pair of types being checked.
  public struct Selection: Equatable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public var game: Game
    /// First type in the matchup.
    public var primary: PokemonType = .fire
    /// Second type selected for the lookup.
    public var secondary: PokemonType = .flying
    /// Incremented when the catalog owner publishes a different reader, even for the same game.
    public internal(set) var readerGeneration = 0
  }

  struct NavigationContext: Equatable, Sendable {
    let selection: Selection
    let generation: Int
    let appearance: Int
  }

  /// Current inputs, results and navigation status of the type checker.
  @ObservableState
  public struct State: Equatable {
    /// Inputs the user currently sees.
    public var selection: Selection
    /// Matching forms from the last successful lookup.
    public var rows: [TypeMatch] = []
    /// Selection that produced the displayed results.
    public var loaded: Selection?
    /// Request counter used to reject stale responses.
    public var generation = 0
    var appearance = 0

    var navigationContext: NavigationContext {
      NavigationContext(selection: selection, generation: generation, appearance: appearance)
    }

    /// Whether a lookup is in progress.
    public var loading = false
    /// Whether the lookup failed.
    public var failed = false
    /// Whether the selected form failed to open.
    public var destinationFailed = false

    /// Starts the checker in the specified game.
    public init(game: Game) { selection = Selection(game: game) }

    /// Whether the current selection has loaded successfully and can open a result.
    public var canNavigate: Bool { loaded == selection && !loading && !failed }

    /// Returns the damage multiplier against the selected types under the current game’s rules.
    public func defense(against type: PokemonType) -> Double {
      TypeEffectiveness(primary: selection.primary, secondary: selection.secondary)
        .defense(for: type, generation: selection.game.typeEffectivenessRulesGeneration)
    }
  }

  /// Events from the type picker, catalog and detail navigation.
  public enum Action: Equatable, Sendable {
    case appeared, disappeared, retry, readerChanged
    case gameChanged(Game)
    case primaryChanged(PokemonType)
    case secondaryChanged(PokemonType)
    case response(Int, [TypeMatch]?)
    case selected(TypeMatch)
    case destinationFailed, dismissDestinationError
  }

  @Dependency(\.typeMatches)
  private var client
  private enum CancelID { case read }
  enum NavigationOutcome { case opened, missing, stale }
  private let commit: @MainActor @Sendable (TypeMatch, NavigationContext) -> NavigationOutcome

  /// Installs the handler that opens a matching form.
  public init(navigate: @escaping @MainActor @Sendable (TypeMatch) -> Bool) {
    self.commit = { row, _ in navigate(row) ? .opened : .missing }
  }

  init(commit: @escaping @MainActor @Sendable (TypeMatch, NavigationContext) -> NavigationOutcome) {
    self.commit = commit
  }

  /// Handles selection changes, lookups and navigation.
  public var body: some ReducerOf<Self> {
    Reduce { state, action in
      switch action {
      case .appeared: guard !state.loading, !state.failed, state.loaded != state.selection else { return .none }
      case .disappeared:
        // Invalidate queued taps even when the next appearance reuses the same results.
        state.appearance += 1
        state.loading = false
        return .cancel(id: CancelID.read)
      case .retry: guard state.failed && !state.loading else { return .none }
      case .readerChanged: state.selection.readerGeneration += 1
      case .gameChanged(let game):
        guard state.selection.game != game else { return .none }
        state.selection.game = game
      case .primaryChanged(let type):
        guard state.selection.primary != type else { return .none }
        state.selection.primary = type
      case .secondaryChanged(let type):
        guard state.selection.secondary != type else { return .none }
        state.selection.secondary = type
      case .response(let generation, let rows):
        guard state.loading, state.generation == generation else { return .none }
        state.loading = false
        state.failed = rows == nil
        if let rows {
          state.rows = rows
          state.loaded = state.selection
        }
        return .none
      case .selected(let row):
        guard state.canNavigate, state.rows.contains(row) else { return .none }
        return .run { [commit, context = state.navigationContext] send in
          if await commit(row, context) == .missing { await send(.destinationFailed) }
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
      return
        .run { [fetch = client.snapshot(), selection = state.selection, generation = state.generation] send in
          let rows = try? await fetch(selection.game, selection.primary, selection.secondary)
          guard !Task.isCancelled else { return }
          await send(.response(generation, rows))
        }
        .cancellable(id: CancelID.read, cancelInFlight: true)
    }
  }
}
