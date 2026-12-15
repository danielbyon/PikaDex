import DesignSystem
import GRDB
import PokedexFeatures
import PokedexResources
import PokedexUI
import SwiftUI

/// Each fixture owns separate in-memory stores. The production client receives only the reader.
@MainActor
public struct PreviewFixtures {
    public let stores: PersistenceStores

    /// Keep the original error available to callers while identifying which fixture operation failed.
    private enum Stage: String {
        case persistence, readerIdentity, seed
    }

    private struct Failure: Error, CustomStringConvertible {
        let stage: Stage
        let cause: Error

        var description: String {
            let error = cause as NSError
            // Database errors may include paths or SQL. Only the reader check reports a type name.
            let detail = stage == .readerIdentity ? " \(cause)" : ""
            return "\(stage.rawValue) \(String(reflecting: type(of: cause))) " +
                "\(error.domain) [\(error.code)]\(detail)"
        }
    }

    public init(populated: Bool) throws {
        var stage = Stage.persistence
        do {
            stores = try PersistenceBootstrap.makeInMemoryForTesting()
            stage = .readerIdentity
            guard let database = stores.nativeCatalog as? DatabaseQueue else {
                throw NativeCatalogError.validation("Expected DatabaseQueue, received \(String(reflecting: type(of: stores.nativeCatalog)))")
            }
            guard populated else { return }
            stage = .seed
            try database.write { db in
                try db.execute(sql: """
                    INSERT INTO dataset VALUES ('sword',30);
                    INSERT INTO pokemon VALUES
                    (1,'sword',423,'Gastrodon','gastrodon',4,'Water','Ground',75,'Medium',NULL,'[]','url','url',2,'sprite'),
                    (2,'sword',6,'Charizard','charizard',1,'Fire','Flying',45,'Medium',NULL,'[]','url','url',1,'sprite');
                    INSERT INTO pokemonForm VALUES
                    (1,1,0,'West Sea Form','Sea','Slug','Entry','Water','Ground',1,1,'Pink',1,1),
                    (2,1,1,'East Sea Form','Sea','Slug','Entry','Water','Ground',1,1,'Blue',1,1),
                    (3,2,0,'Charizard','Flame','Flame','Entry','Fire','Flying',1,1,'Red',1,1);
                    INSERT INTO pokedexNumber VALUES (1,'national',423),(2,'national',6);
                    """)
            }
        } catch {
            throw Failure(stage: stage, cause: error)
        }
    }
}

/// Scene construction is explicit so neither comparison nor inspection needs a live app root.
@MainActor
public enum CheckerScenes {
    private static func form(_ name: String, ordinal: Int) -> TypeMatch {
        TypeMatch(game: .sword, speciesIndex: 423, ordinal: ordinal, number: 423,
                  pokemonName: "Gastrodon", formName: name, primary: .water, secondary: .ground)
    }

    public static func checker(_ scenario: String, resultsOnly: Bool = false) -> some View {
        let checker = content(scenario)
        return NavigationStack {
            if resultsOnly {
                Form { checker.resultsSection }
            } else {
                checker
            }
        }
        .navigationStore(NavigationStore())
        .transaction { $0.disablesAnimations = true }
    }

    /// A gallery destination inherits the enclosing stack and its Home action.
    static func content(_ scenario: String) -> DualTypeCheckerView {
        var state = DualTypeChecker.State(game: .sword)
        state.rows = [TypeMatch(game: .sword, speciesIndex: 6, ordinal: 0, number: 6,
                                pokemonName: "Charizard", formName: "Charizard", primary: .fire, secondary: .flying)]
        switch scenario {
        case "dual.default.compact", "dual.duo.outer", "dual.duo.inner", "dual.destination.failure":
            state.destinationFailed = scenario == "dual.destination.failure"
        case "dual.water-ground.regular", "dual.forms.narrow", "dual.accessibility.compact":
            state.selection.primary = .water
            state.selection.secondary = .ground
            state.rows = [form("West Sea Form", ordinal: 0), form("East Sea Form", ordinal: 1)]
        case "dual.earlier-generation":
            state.selection.game = .black
            state.selection.primary = .steel
            state.rows = []
        case "dual.equal-types.empty":
            state.selection.secondary = .fire
            state.rows = []
        case "dual.loading", "dual.failure.initial":
            state.rows = []
            state.loading = scenario == "dual.loading"
            state.failed = !state.loading
        case "dual.failure.retained":
            state.loaded = state.selection
            state.selection.primary = .water
            state.failed = true
        default:
            preconditionFailure("Unknown checker scenario")
        }
        if !state.failed && !state.loading { state.loaded = state.selection }
        let fixtures: PreviewFixtures
        do {
            fixtures = try PreviewFixtures(populated: !state.rows.isEmpty)
        } catch {
            preconditionFailure("Could not create a preview catalog: \(error)")
        }
        let queries = PokemonReferenceQueries(reader: fixtures.stores.nativeCatalog)
        return DualTypeCheckerView(initialState: state, client: TypeMatchClient(currentReader: { queries })) { _ in false }
    }
}

/// Reuse the production controls and the same values as their component previews.
@MainActor
public enum ComponentScenes {
    private struct Selector: View {
        @State private var selected: PokemonType = .fire

        var body: some View {
            TypeSelector(title: "Primary Type", selectedType: $selected)
        }
    }

    public static func selectorPrimary() -> some View {
        Selector()
    }

    public static func effectivenessDouble() -> some View {
        PokemonTypeEffectivenessCell(type: .fire, value: 2)
    }

    public static func effectivenessQuarter() -> some View {
        PokemonTypeEffectivenessCell(type: .fire, value: 0.25, equalWidths: false, isSmall: false)
    }

    public static func gridDefense() -> some View {
        PokemonTypeEffectiveness(primaryType: .fire, secondaryType: .flying, kind: .defense, game: .sword)
    }

    public static func gridOffense() -> some View {
        PokemonTypeEffectiveness(primaryType: .electric, secondaryType: nil, kind: .offense, game: .sword)
    }

    public static func rowCharizard() -> some View {
        PokemonCell(pokemon: .charizard, pokedex: .national)
    }

    public static func badgeBlue() -> some View {
        Badge(title: "Hello World", fillColor: .blue)
    }

    public static func spriteCandy() -> some View {
        Sprite("rare-candy", bundle: .resources)
    }
}

/// Playbook and verification use the same factories as the reviewed declarations.
@MainActor
public enum PreviewScene {
    /// Create one destination for each gallery push. Components have no checker wrapper.
    public static func galleryDestination(_ name: String) -> AnyView {
        if name.hasPrefix("dual.") {
            return AnyView(CheckerScenes.content(name))
        }
        return view(name)
    }

    public static func view(_ name: String, resultsOnly: Bool = false) -> AnyView {
        switch name {
        case "component.selector.primary": AnyView(ComponentScenes.selectorPrimary())
        case "component.effectiveness.double": AnyView(ComponentScenes.effectivenessDouble())
        case "component.effectiveness.quarter": AnyView(ComponentScenes.effectivenessQuarter())
        case "component.grid.defense": AnyView(ComponentScenes.gridDefense())
        case "component.grid.offense": AnyView(ComponentScenes.gridOffense())
        case "component.row.charizard": AnyView(ComponentScenes.rowCharizard())
        case "component.badge.blue": AnyView(ComponentScenes.badgeBlue())
        case "component.sprite.candy": AnyView(ComponentScenes.spriteCandy())
        default: AnyView(CheckerScenes.checker(name, resultsOnly: resultsOnly))
        }
    }
}

#if DEBUG && targetEnvironment(simulator)
/// The test bundle selects a fixture. SwiftUI owns its lifetime in the Playbook window.
@MainActor @Observable
public final class PresentationFixture {
    public static let shared = PresentationFixture()
    public var scenario: String?
    public var mounted: String?
    private init() {}
}
#endif
