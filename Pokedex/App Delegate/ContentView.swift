//
//  ContentView.swift
//  Pokedex
//
//  Created by Daniel Byon on 11/11/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import Dependencies
import SwiftUI

enum ContentViewSheet: Hashable {
    case selectGame
    case settings
    case store
}

struct ContentView: View {

    /// Leaves room for the grid's horizontal padding in a 320-point compact viewport.
    static let accessibilityHomeGridMinimumWidth: CGFloat = 288

    @Environment(\.appDependencyContext) private var appDependencyContext
    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @Environment(\.dynamicTypeSize) private var dynamicTypeSize
    @Dependency(\.appSettings) var settings
    @SceneStorage("navigationPath") private var navigationData: Data?
    @State private var columnVisibility: NavigationSplitViewVisibility = .doubleColumn
    @StateObject private var navigationStore = NavigationStore()
    @StateObject private var sheetState = SheetState<ContentViewSheet>()
    let continuity: ContentViewContinuityProbe?
    let isTestProfileActive: Bool

    private var spacing: CGFloat { 16.0 }
    private var largeButtonHeight: CGFloat { 150.0 }
    private var mediumButtonHeight: CGFloat { 80 }
    private var smallButtonHeight: CGFloat { (largeButtonHeight - spacing) / 3.0 }
    private var normalItemColor: Color { AppColor.gray.color }
    private var machineListTitle: String {
        var titleComponents: [String] = []
        if settings.currentGame.datasetFeatures.showsTMs {
            titleComponents.append("TMs")
        }
        if settings.currentGame.datasetFeatures.showsHMs {
            titleComponents.append("HMs")
        }
        if settings.currentGame.datasetFeatures.showsTRs {
            titleComponents.append("TRs")
        }
        guard !titleComponents.isEmpty else { return "Machines" }
        return titleComponents.joined(separator: " / ")
    }
    private var homeGridColumns: [GridItem] {
        [GridItem(.adaptive(
            minimum: dynamicTypeSize.isAccessibilitySize ? Self.accessibilityHomeGridMinimumWidth : 148,
            maximum: dynamicTypeSize.isAccessibilitySize ? 450 : 280
        ), spacing: spacing)]
    }

    init(
        continuity: ContentViewContinuityProbe? = nil,
        isTestProfileActive: Bool = false
    ) {
        self.continuity = continuity
        self.isTestProfileActive = isTestProfileActive
    }

    var body: some View {
        NavigationStack(path: $navigationStore.path) {
            ScrollView {
                LazyVGrid(columns: homeGridColumns, spacing: spacing) {
                    Section {
                        contentButtons()
                    } header: {
                        header()
                    } footer: {
                        Divider()
                    }

                    Section {
                        settingsButtons()
                    } header: {
                        gameSelectorButton()
                    }
                }
                .background {
                    if continuity?.onHomeGridGeometry != nil {
                        GeometryReader { geometry in
                            Color.clear
                                // Measure the grid before its outer padding.
                                .onAppear {
                                    reportHomeGridGeometry(geometry.size)
                                }
                                .onChange(of: geometry.size) { _, size in
                                    reportHomeGridGeometry(size)
                                }
                        }
                    }
                }
                .padding()
            }
            .navigationTitle(AppConstants.appName)
            .navigationBarTitleDisplayMode(.inline)
            .navigationDestination(for: Route.self) { route in
                dependencyContext.withValues {
                    destination(for: route)
                }
            }
            .sheet(isPresented: $sheetState.isShowing) {
                sheetDestination()
                    .colorSchemeModifier()
            }
            .onOpenURL(perform: handleURL)
        }
        .overlay(alignment: .topLeading) {
            if isTestProfileActive {
                Text("Isolated test profile active")
                    .font(.system(size: 1))
                    .accessibilityIdentifier("pokedex.appLaunchProfile.active")
                    .opacity(0.01)
                    .allowsHitTesting(false)
            }
        }
        .navigationStore(navigationStore)
        .background {
            if continuity != nil {
                GeometryReader { geometry in
                    Color.clear
                        .onAppear {
                            reportGeometry(geometry.size, frame: geometry.frame(in: .global))
                        }
                        .onChange(of: geometry.size) { _, size in
                            reportGeometry(size, frame: geometry.frame(in: .global))
                            reportRootState()
                        }
                        .onChange(of: horizontalSizeClass) { _, _ in
                            reportGeometry(geometry.size, frame: geometry.frame(in: .global))
                        }
                }
            }
        }
        .onAppear {
            reportRootState()
            continuity?.onRootActionsReady?(
                ContentViewRootActions(
                    navigationOwner: navigationStore,
                    sheetOwner: sheetState,
                    setNavigationPath: { routes in
                        navigationStore.path = NavigationPath(routes)
                    },
                    presentSheet: { sheet in
                        sheetState.state = sheet
                    },
                    dismissSheet: {
                        sheetState.state = nil
                    },
                    openURL: handleURL
                )
            )
        }
        .onChange(of: navigationStore.path.count) { _, _ in
            reportRootState()
        }
        .onChange(of: sheetState.state) { _, _ in
            reportRootState()
        }
        .onChange(of: horizontalSizeClass) { _, _ in
            reportRootState()
        }
    }

    private func reportRootState() {
        continuity?.onRootSnapshot?(
            ContentViewRootSnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                navigationStoreID: ObjectIdentifier(navigationStore),
                navigationPathCount: navigationStore.path.count,
                sheetStateID: ObjectIdentifier(sheetState),
                presentedSheet: sheetState.state,
                isSheetPresented: sheetState.isShowing,
                selectedGame: settings.currentGame
            )
        )
    }

    /// Records the measured bounds and horizontal size class of the mounted root.
    private func reportGeometry(_ size: CGSize, frame: CGRect) {
        continuity?.onGeometry?(
            ContentViewGeometrySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                size: size,
                frame: frame,
                horizontalSizeClass: horizontalSizeClass
            )
        )
    }

    /// Reports the home grid's rendered bounds and Dynamic Type size.
    private func reportHomeGridGeometry(_ size: CGSize) {
        continuity?.onHomeGridGeometry?(
            ContentViewGridGeometrySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                dynamicTypeSize: dynamicTypeSize,
                size: size
            )
        )
    }

    @ViewBuilder
    private func destination(for route: Route) -> some View {
        Group {
            switch route {
        case .battleAssistant(let battleAssistant):
            switch battleAssistant {
            case .selectPokemon(let game, let onSelect):
                SelectPokemonForm(game: game)
                    .onSelectPokemonForm(action: onSelect)
            }
        case .content(let content):
            switch content {
            case .ability(let ability, let game, let pokedex):
                AbilityView(ability: ability, game: game, pokedex: pokedex)
            case .abilityPokemonForm(let pokemonForm, let pokedex):
                PokemonView(abilityPokemonForm: pokemonForm, pokedex: pokedex)
            case .evolutionPokemonForm(let pokemonForm, pokedex: let pokedex):
                PokemonView(evolutionPokemonForm: pokemonForm, pokedex: pokedex)
            case .item(let item):
                ItemView(item: item)
            case .learnset(let pokemonForm, let game, let learnsetType):
                PokemonLearnsetView(form: pokemonForm, game: game, learnsetType: learnsetType)
            case .learnsetPokemonForm(let pokemonForm):
                PokemonView(learnsetPokemonForm: pokemonForm)
            case .location(let location):
                LocationView(location: location)
            case .move(let move):
                MoveView(move: move)
            case let .pokemon(pokemon, pokedex, previousPokemonProvider, nextPokemonProvider):
                PokemonView(
                    pokemon: pokemon,
                    pokedex: pokedex,
                    previousPokemonProvider: previousPokemonProvider,
                    nextPokemonProvider: nextPokemonProvider
                )
            case .pokemonDetailForm(let pokemonDetailForm, let pokedex):
                PokemonView(pokemonDetailForm: pokemonDetailForm, pokedex: pokedex)
            case .pokemonLocations(let pokemonDetailForm):
                PokemonLocations(pokemonForm: pokemonDetailForm)
            case .team(_, _, let team):
                TeamView(viewModel: team, continuity: continuity)
            case .teamMember(_, _, _, let teamMember):
                TeamMemberView(viewModel: teamMember, continuity: continuity)
            case .type(let type, let game):
                TypeView(type: type, game: game)
            }
        case .tab(let tab):
            switch tab {
            case .abilities:
                AbilityList(game: settings.currentGame)
            case .battleAssistant:
                BattleAssistant(
                    game: settings.currentGame,
                    userDefaults: continuity?.battleAssistantUserDefaults ?? .appGroup,
                    continuity: continuity,
                    dataStore: dependencyContext.persistenceStores?.pokedex
                )
            case .dualType:
                if let stores = dependencyContext.persistenceStores {
                    DualTypeChecker(game: settings.currentGame, stores: stores,
                                    navigation: navigationStore)
                        #if DEBUG && targetEnvironment(simulator)
                        .observingContinuity(continuity)
                        #endif
                } else {
                    Text("The Pokémon catalog is unavailable.")
                }
            case .moves:
                MoveList(game: settings.currentGame)
            case .items:
                ItemList(game: settings.currentGame)
            case .locations:
                LocationList(game: settings.currentGame)
            case .machines:
                MachineList(title: machineListTitle, game: settings.currentGame)
            case .natures:
                NatureList()
            case .pokemon:
                PokemonList(
                    game: settings.currentGame,
                    userDefaults: continuity?.pokemonListUserDefaults ?? .standard,
                    continuity: continuity
                )
            case .teams:
                TeamList(
                    game: settings.currentGame,
                    dependencyContext: dependencyContext,
                    continuity: continuity
                )
            case .types:
                TypeList(game: settings.currentGame)
            }
        case .url(let url):
            SafariView(url: url)
            }
        }
        .background {
            if continuity != nil {
                GeometryReader { geometry in
                    Color.clear
                        .onAppear {
                            reportNavigationDestination(route)
                        }
                        // Track the displayed route when its width changes within one size class.
                        .onChange(of: geometry.size) { _, _ in
                            reportNavigationDestination(route)
                        }
                }
            }
        }
        .onChange(of: horizontalSizeClass) { _, _ in
            reportNavigationDestination(route)
        }
    }

    /// Reports the mounted destination when it appears or its available bounds change.
    private func reportNavigationDestination(_ route: Route) {
        continuity?.onNavigationDestination?(ContentViewRouteIdentity(route))
    }

    @ViewBuilder
    private func contentButtons() -> some View {
        Group {
            NavigationLink(value: Route.tab(.pokemon)) {
                BigColoredButton(title: "Pokémon", fillColor: AppColor.red.color)
            }
            .frame(minHeight: mediumButtonHeight)

            NavigationLink(value: Route.tab(.moves)) {
                BigColoredButton(title: "Moves", fillColor: AppColor.blue.color)
            }
            .frame(minHeight: mediumButtonHeight)

            NavigationLink(value: Route.tab(.locations)) {
                BigColoredButton(title: "Locations", fillColor: AppColor.orange.color)
            }
            .frame(minHeight: mediumButtonHeight)

            NavigationLink(value: Route.tab(.items)) {
                BigColoredButton(title: "Items", fillColor: AppColor.teal.color)
            }
            .frame(minHeight: mediumButtonHeight)
        }

        if settings.currentGame.datasetFeatures.showsAbilities {
            NavigationLink(value: Route.tab(.abilities)) {
                BigColoredButton(title: "Abilities", textColor: .black, fillColor: normalItemColor)
            }
        }

        NavigationLink(value: Route.tab(.natures)) {
            BigColoredButton(title: "Natures", textColor: .black, fillColor: normalItemColor)
        }

        NavigationLink(value: Route.tab(.types)) {
            BigColoredButton(title: "Types", textColor: .black, fillColor: normalItemColor)
        }

        if settings.currentGame.datasetFeatures.showsMachines {
            NavigationLink(value: Route.tab(.machines)) {
                BigColoredButton(title: machineListTitle, textColor: .black, fillColor: normalItemColor)
            }
        }

        NavigationLink(value: Route.tab(.dualType)) {
            BigColoredButton(title: "Dual Type Checker", textColor: .black, fillColor: normalItemColor)
        }

        NavigationLink(value: Route.tab(.battleAssistant)) {
            BigColoredButton(title: "Battle Assistant", textColor: .black, fillColor: normalItemColor)
        }

        NavigationLink(value: Route.tab(.teams)) {
            BigColoredButton(title: "Teams", textColor: .black, fillColor: normalItemColor)
        }
    }

    @ViewBuilder
    private func settingsButtons() -> some View {
        Button {
            sheetState.state = .store
        } label: {
            BigColoredButton(icon: Image(systemName: "cart"), title: "Store", fillColor: Color(.systemBlue))
        }

        Button {
            sheetState.state = .settings
        } label: {
            BigColoredButton(icon: Image(systemName: "gear"), title: "Settings", textColor: .black, fillColor: normalItemColor)
        }
    }

    private func header() -> some View {
        Text("Pokémon \(settings.currentGame.title)")
            .font(.largeTitle)
            .bold()
            .multilineTextAlignment(.leading)
            .frame(maxWidth: .infinity, alignment: .leading)
    }

    private func gameSelectorButton() -> some View {
        Button {
            sheetState.state = .selectGame
        } label: {
            BigColoredButton(icon: Image(systemName: "gamecontroller"), title: "Choose Game", fillColor: Color(.systemBlue))
        }
    }

    private var dependencyContext: AppDependencyContext {
        guard let appDependencyContext else {
            preconditionFailure("ContentView requires app dependency context.")
        }
        return appDependencyContext
    }

    private func sheetDestination() -> some View {
        Group {
            switch sheetState.state {
            case .selectGame:
                NavigationStack {
                    dependencyContext.withValues { GameSelector() }
                }
            case .settings:
                NavigationStack {
                    dependencyContext.withValues { Settings() }
                }
            case .store:
                NavigationStack {
                    Store(dependencyContext: dependencyContext)
                }
            case .none:
                EmptyView()
            }
        }
        .onAppear {
            continuity?.onRootSheetVisibility?(true)
        }
        .onDisappear {
            continuity?.onRootSheetVisibility?(false)
        }
    }

    private func handleURL(_ url: URL) {
        AppURLHandler.handle(
            url,
            selectGame: { settings.currentGame = $0 },
            openPokemon: { navigationStore.path = .init([Route.tab(.pokemon)]) },
            openTeams: { navigationStore.path = .init([Route.tab(.teams)]) }
        )
    }

}

/// Applies the game and section changes used when the app opens a URL.
enum AppURLHandler {

    static func handle(
        _ url: URL,
        selectGame: (Game) -> Void,
        openPokemon: () -> Void,
        openTeams: () -> Void
    ) {
        guard url.isDeepLink else {
            debugPrint("Unsupported URL: \(url)")
            return
        }

        if let game = url.game {
            selectGame(game)
        }

        switch url.supportedHost {
        case .pokemon:
            openPokemon()
        case .teams:
            openTeams()
        default:
            debugPrint("Unsupported host: \(url)")
        }
    }
}

/// Reports root state while leaving its navigation and presentation models owned by SwiftUI.
struct ContentViewContinuityProbe {
    /// Identifies one probe value so mounted views can refresh callbacks when it changes.
    let identity = UUID()
    let transitionGeneration: () -> Int
    let onGeometry: ((ContentViewGeometrySnapshot) -> Void)?
    let onHomeGridGeometry: ((ContentViewGridGeometrySnapshot) -> Void)?
    let onRootSnapshot: ((ContentViewRootSnapshot) -> Void)?
    let onRootActionsReady: ((ContentViewRootActions) -> Void)?
    let onNavigationDestination: ((ContentViewRouteIdentity) -> Void)?
    let onRootSheetVisibility: ((Bool) -> Void)?
    let onPokemonListSnapshot: ((PokemonListContinuitySnapshot) -> Void)?
    let onPokemonListActionsReady: ((PokemonListContinuityActions) -> Void)?
    let onPokemonFilterVisibility: ((Bool) -> Void)?
    let onPokemonFilterGeometry: ((PokemonFilterGeometrySnapshot) -> Void)?
    let onBattleAssistantSnapshot: ((BattleAssistantContinuitySnapshot) -> Void)?
    let onBattleAssistantActionsReady: ((BattleAssistantContinuityActions) -> Void)?
    let onBattleAssistantLearnsetSnapshot: ((BattleAssistantLearnsetSnapshot) -> Void)?
    #if DEBUG && targetEnvironment(simulator)
    var onDualTypeSnapshot: ((DualTypeContinuitySnapshot) -> Void)?
    var onDualTypeActionsReady: ((DualTypeContinuityActions) -> Void)?
    #endif
    let onTeamListSnapshot: ((TeamListContinuitySnapshot) -> Void)?
    let onTeamListActionsReady: ((TeamListContinuityActions) -> Void)?
    let onTeamListCellGeometry: ((TeamListCellGeometrySnapshot) -> Void)?
    let onTeamViewSnapshot: ((TeamViewContinuitySnapshot) -> Void)?
    let onTeamViewActionsReady: ((TeamViewContinuityActions) -> Void)?
    let onTeamViewCellGeometry: ((TeamViewCellGeometrySnapshot) -> Void)?
    let onTeamMemberSnapshot: ((TeamMemberContinuitySnapshot) -> Void)?
    let onTeamMemberActionsReady: ((TeamMemberContinuityActions) -> Void)?
    let onTeamMemberEditorVisibility: ((Bool) -> Void)?
    let onTeamMemberEditorSnapshot: ((TeamMemberEditorContinuitySnapshot) -> Void)?
    let onTeamMemberEditorActionsReady: ((TeamMemberEditorContinuityActions) -> Void)?
    let pokemonListUserDefaults: UserDefaults?
    let battleAssistantUserDefaults: UserDefaults?

    init(
        transitionGeneration: @escaping () -> Int = { 0 },
        onGeometry: ((ContentViewGeometrySnapshot) -> Void)? = nil,
        onHomeGridGeometry: ((ContentViewGridGeometrySnapshot) -> Void)? = nil,
        onRootSnapshot: ((ContentViewRootSnapshot) -> Void)? = nil,
        onRootActionsReady: ((ContentViewRootActions) -> Void)? = nil,
        onNavigationDestination: ((ContentViewRouteIdentity) -> Void)? = nil,
        onRootSheetVisibility: ((Bool) -> Void)? = nil,
        onPokemonListSnapshot: ((PokemonListContinuitySnapshot) -> Void)? = nil,
        onPokemonListActionsReady: ((PokemonListContinuityActions) -> Void)? = nil,
        onPokemonFilterVisibility: ((Bool) -> Void)? = nil,
        onPokemonFilterGeometry: ((PokemonFilterGeometrySnapshot) -> Void)? = nil,
        onBattleAssistantSnapshot: ((BattleAssistantContinuitySnapshot) -> Void)? = nil,
        onBattleAssistantActionsReady: ((BattleAssistantContinuityActions) -> Void)? = nil,
        onBattleAssistantLearnsetSnapshot: ((BattleAssistantLearnsetSnapshot) -> Void)? = nil,
        onTeamListSnapshot: ((TeamListContinuitySnapshot) -> Void)? = nil,
        onTeamListActionsReady: ((TeamListContinuityActions) -> Void)? = nil,
        onTeamListCellGeometry: ((TeamListCellGeometrySnapshot) -> Void)? = nil,
        onTeamViewSnapshot: ((TeamViewContinuitySnapshot) -> Void)? = nil,
        onTeamViewActionsReady: ((TeamViewContinuityActions) -> Void)? = nil,
        onTeamViewCellGeometry: ((TeamViewCellGeometrySnapshot) -> Void)? = nil,
        onTeamMemberSnapshot: ((TeamMemberContinuitySnapshot) -> Void)? = nil,
        onTeamMemberActionsReady: ((TeamMemberContinuityActions) -> Void)? = nil,
        onTeamMemberEditorVisibility: ((Bool) -> Void)? = nil,
        onTeamMemberEditorSnapshot: ((TeamMemberEditorContinuitySnapshot) -> Void)? = nil,
        onTeamMemberEditorActionsReady: ((TeamMemberEditorContinuityActions) -> Void)? = nil,
        pokemonListUserDefaults: UserDefaults? = nil,
        battleAssistantUserDefaults: UserDefaults? = nil
    ) {
        self.transitionGeneration = transitionGeneration
        self.onGeometry = onGeometry
        self.onHomeGridGeometry = onHomeGridGeometry
        self.onRootSnapshot = onRootSnapshot
        self.onRootActionsReady = onRootActionsReady
        self.onNavigationDestination = onNavigationDestination
        self.onRootSheetVisibility = onRootSheetVisibility
        self.onPokemonListSnapshot = onPokemonListSnapshot
        self.onPokemonListActionsReady = onPokemonListActionsReady
        self.onPokemonFilterVisibility = onPokemonFilterVisibility
        self.onPokemonFilterGeometry = onPokemonFilterGeometry
        self.onBattleAssistantSnapshot = onBattleAssistantSnapshot
        self.onBattleAssistantActionsReady = onBattleAssistantActionsReady
        self.onBattleAssistantLearnsetSnapshot = onBattleAssistantLearnsetSnapshot
        self.onTeamListSnapshot = onTeamListSnapshot
        self.onTeamListActionsReady = onTeamListActionsReady
        self.onTeamListCellGeometry = onTeamListCellGeometry
        self.onTeamViewSnapshot = onTeamViewSnapshot
        self.onTeamViewActionsReady = onTeamViewActionsReady
        self.onTeamViewCellGeometry = onTeamViewCellGeometry
        self.onTeamMemberSnapshot = onTeamMemberSnapshot
        self.onTeamMemberActionsReady = onTeamMemberActionsReady
        self.onTeamMemberEditorVisibility = onTeamMemberEditorVisibility
        self.onTeamMemberEditorSnapshot = onTeamMemberEditorSnapshot
        self.onTeamMemberEditorActionsReady = onTeamMemberEditorActionsReady
        self.pokemonListUserDefaults = pokemonListUserDefaults
        self.battleAssistantUserDefaults = battleAssistantUserDefaults
    }
}

/// A value-only report of the root view's current presentation and owner identities.
struct ContentViewRootSnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let navigationStoreID: ObjectIdentifier
    let navigationPathCount: Int
    let sheetStateID: ObjectIdentifier
    let presentedSheet: ContentViewSheet?
    let isSheetPresented: Bool
    let selectedGame: Game
}

enum ContentViewRouteIdentity: Hashable {
    case tab(Tab)
    case team(game: Game, teamID: UUID, viewModelID: ObjectIdentifier)
    case teamMember(game: Game, teamID: UUID, memberID: UUID, viewModelID: ObjectIdentifier)
    case other

    init(_ route: Route) {
        switch route {
        case .tab(let tab):
            self = .tab(tab)
        case .content(.team(let game, let teamID, let viewModel)):
            self = .team(game: game, teamID: teamID, viewModelID: ObjectIdentifier(viewModel))
        case .content(.teamMember(let game, let teamID, let memberID, let viewModel)):
            self = .teamMember(
                game: game,
                teamID: teamID,
                memberID: memberID,
                viewModelID: ObjectIdentifier(viewModel)
            )
        default:
            self = .other
        }
    }
}

struct ContentViewGeometrySnapshot {
    let generation: Int
    let size: CGSize
    let frame: CGRect
    let horizontalSizeClass: UserInterfaceSizeClass?
}

/// A measured snapshot of the home grid at its current Dynamic Type size.
struct ContentViewGridGeometrySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let dynamicTypeSize: DynamicTypeSize
    let size: CGSize
}

/// Provides short-lived operations on the root view's current state.
struct ContentViewRootActions {
    let navigationOwner: AnyObject
    let sheetOwner: AnyObject
    let setNavigationPath: ([Route]) -> Void
    let presentSheet: (ContentViewSheet) -> Void
    let dismissSheet: () -> Void
    let openURL: (URL) -> Void
}

#if DEBUG
struct ContentView_Previews: PreviewProvider {
    static var previews: some View {
        PreviewDependencyRoot {
            Group {
                ContentView()
                ContentView()
                    .environment(\.colorScheme, .dark)
            }
        }
    }
}
#endif
