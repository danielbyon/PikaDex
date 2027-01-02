import ComposableArchitecture
import Foundation

enum ContentViewSheet: Hashable {
  case selectGame
  case settings
  case store
}

/// Keeps root navigation and sheet presentation in the app-scoped store.
@Reducer
struct AppRootFeature {
  @ObservableState
  struct State: Equatable {
    /// Destinations held by the app's main navigation stack.
    var path: [Route] = []
    /// Sheet presented above the main stack, when one is open.
    var sheet: ContentViewSheet?
  }

  /// Events that update the main path or present a root sheet.
  enum Action: Equatable {
    case pathChanged([Route])
    case openRoute(Route)
    case popToRoot
    case presentSheet(ContentViewSheet)
    case dismissSheet
  }

  var body: some ReducerOf<Self> {
    Reduce { state, action in
      switch action {
      case .pathChanged(let path): state.path = path
      case .openRoute(let route): state.path.append(route)
      case .popToRoot: state.path.removeAll()
      case .presentSheet(let sheet): state.sheet = sheet
      case .dismissSheet: state.sheet = nil
      }
      return .none
    }
  }
}

/// Sends imperative destinations through the root navigation reducer.
@MainActor
struct RootNavigationCommands {
  let openRoute: @MainActor @Sendable (Route) -> Void
  let popToRoot: @MainActor @Sendable () -> Void

  init(store: StoreOf<AppRootFeature>) {
    openRoute = { store.send(.openRoute($0)) }
    popToRoot = { store.send(.popToRoot) }
  }
}

/// Applies the game and section changes used when the app opens a URL.
enum AppURLHandler {
  static func handle(_ url: URL, selectGame: (Game) -> Void, openPokemon: () -> Void, openTeams: () -> Void) {
    guard url.isDeepLink else {
      debugPrint("Unsupported URL: \(url)")
      return
    }

    if let game = url.game { selectGame(game) }

    switch url.supportedHost {
    case .pokemon: openPokemon()
    case .teams: openTeams()
    default: debugPrint("Unsupported host: \(url)")
    }
  }
}
