import PokedexFeatures
import PokedexUI
import SwiftUI

/// Preserve the feature store across layout changes and detail navigation.
struct DualTypeChecker: View {
  let game: Game
  let stores: PersistenceStores
  @StateObject
  private var session: DualTypeSession

  init(game: Game, stores: PersistenceStores, navigationCommands: RootNavigationCommands) {
    self.game = game
    self.stores = stores
    _session = StateObject(
      wrappedValue: DualTypeSession(game: game, stores: stores) { row, catalog in
        Self.open(row, in: catalog, openRoute: navigationCommands.openRoute)
      }
    )
  }

  static func open(
    _ row: PokemonReferenceQueries.TypeMatch,
    in catalog: DataStore,
    openRoute: (Route) -> Void,
  ) -> Bool {
    guard let form = try? catalog.resolveDetailForm(for: row) else { return false }
    openRoute(.content(.pokemonDetailForm(form, pokedex: .national)))
    return true
  }

  var body: some View {
    DualTypeCheckerView(session: session)
      .onChange(of: ObjectIdentifier(stores)) { _, _ in session.replaceStores(stores) }
      .onChange(of: game) { _, value in session.updateGame(value) }
  }
}
