import Combine
import CoreData
import Foundation
import Dependencies
@testable import PokedexCore
import StoreKit
import Synchronization
import SwiftUI
import UIKit
import XCTest
@testable import PokedexUI
@testable import PikaDex

@MainActor
final class DependencyAndTeamStoreTests: XCTestCase {

    #if DEBUG && targetEnvironment(simulator)
    func testHostedXCTestUsesIsolatedStartupDependencies() throws {
        let host = try XCTUnwrap(PokedexApp.activeTestHost)
        XCTAssertEqual(host.bundlePath, "PlugIns/PokedexConcurrencyTests.xctest")
        XCTAssertFalse(host.defaults === UserDefaults.standard)
        XCTAssertFalse(host.defaults === UserDefaults.appGroup)
        XCTAssertFalse(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.isEmpty)
    }

    func testHostedXCTestSessionsDoNotShareSettingsTeamsOrUserData() throws {
        let active = try XCTUnwrap(PokedexApp.activeTestHost)
        let other = try HostedTestSession(bundlePath: active.bundlePath)
        other.settings.currentGame = .red
        other.purchases.purchaseState = -1
        other.teams[.sword] = [Team(name: "Only in second host")]
        other.teams.flushPendingWrites()
        XCTAssertNotEqual(active.settings.currentGame, .red)
        XCTAssertNotEqual(active.purchases.purchaseState, -1)
        XCTAssertTrue(active.teams[.sword].isEmpty)
        XCTAssertFalse(active.stores.userData === other.stores.userData)
        XCTAssertFalse(active.stores.nativeCatalog === other.stores.nativeCatalog)
        XCTAssertTrue(PokedexApp.activeTestHost === active)
    }

    func testHostedXCTestCannotStartLiveStoreOperations() async throws {
        let host = try XCTUnwrap(PokedexApp.activeTestHost)
        do {
            _ = try await host.client.requestProducts()
            XCTFail("Product requests must be disabled at startup")
        } catch StoreClientError.unableToMakePayments {
            XCTAssertTrue(PokedexApp.activeTestHost === host)
        }
    }
    #endif

    func testPreviewRootsKeepSettingsPurchasesAndCatalogsSeparate() throws {
        let first = PreviewDependencies()
        let second = PreviewDependencies()
        first.appSettings.currentGame = .red
        first.appSettings.shouldUseMetersForHeight = false
        first.purchasedProductState.purchaseState = -1
        first.teamStore[.sword] = [Team(name: "Preview")]
        XCTAssertEqual(second.appSettings.currentGame, .sword)
        XCTAssertTrue(second.appSettings.shouldUseMetersForHeight)
        XCTAssertEqual(second.purchasedProductState.purchaseState, PokepediaProduct.defaultPurchaseValue)
        XCTAssertEqual(second.teamStore[.sword], [])
        XCTAssertFalse(first.stores.pokedex === second.stores.pokedex)
        XCTAssertFalse(first.stores.nativeCatalog === second.stores.nativeCatalog)
        XCTAssertFalse(first.stores.userData === second.stores.userData)
    }

    func testAppDependencyScopeReusesExactInstancesAcrossRepeatedCompositions() throws {
        let settings = AppSettings()
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let purchasedProductState = purchaseHarness.state
        let persistenceStores = try PersistenceBootstrap.makeInMemoryForTesting()
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let storeClient = TestStoreClient()
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(storeClient)
        )

        let compose = {
            dependencyScope.withValues(
                appSettings: settings,
                purchasedProductState: purchasedProductState,
                teamStore: teamStore,
                persistenceStores: persistenceStores
            ) {
                @Dependency(\.appSettings) var resolvedSettings
                @Dependency(\.purchasedProductState) var resolvedPurchaseState
                @Dependency(\.storeClient) var resolvedStoreClient
                @Dependency(\.teamStore) var resolvedTeamStore
                @Dependency(\.pokedexDataStore) var resolvedPokedexDataStore
                @Dependency(\.userDataDataStore) var resolvedUserDataDataStore
                @Dependency(\.nativeCatalogDatabase) var resolvedNativeCatalogDatabase

                return (
                    appSettings: resolvedSettings,
                    purchasedProductState: resolvedPurchaseState,
                    storeClientReference: resolvedStoreClient,
                    teamStore: resolvedTeamStore,
                    pokedexDataStore: resolvedPokedexDataStore,
                    userDataDataStore: resolvedUserDataDataStore,
                    nativeCatalogDatabase: resolvedNativeCatalogDatabase
                )
            }
        }

        let first = compose()
        let second = compose()

        for resolved in [first, second] {
            XCTAssertTrue(resolved.appSettings === settings)
            XCTAssertTrue(resolved.purchasedProductState === purchasedProductState)
            XCTAssertTrue(resolved.storeClientReference === dependencyScope.storeClientReference)
            XCTAssertTrue((resolved.storeClientReference.client as AnyObject) === storeClient)
            XCTAssertTrue((resolved.teamStore as AnyObject) === teamStore)
            XCTAssertTrue(resolved.pokedexDataStore === persistenceStores.pokedex)
            XCTAssertTrue(resolved.userDataDataStore === persistenceStores.userData)
            XCTAssertTrue(
                (resolved.nativeCatalogDatabase as AnyObject) === (persistenceStores.nativeCatalog as AnyObject)
            )
        }
    }

    func testHostedDeferredScreensUseAppOwnedDependencies() async throws {
        let settings = AppSettings()
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let purchasedProductState = purchaseHarness.state
        let persistenceStores = try PersistenceBootstrap.makeInMemoryForTesting()
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let storeClient = TestStoreClient()
        let productRequest = expectation(description: "The hosted Store uses the injected client")
        storeClient.productRequestObserver = { productRequest.fulfill() }
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(storeClient)
        )

        for screen in HostedDependencyScreen.allCases {
            try await assertHostedScreen(
                screen,
                dependencyScope: dependencyScope,
                settings: settings,
                purchasedProductState: purchasedProductState,
                teamStore: teamStore,
                persistenceStores: persistenceStores,
                productRequest: productRequest
            )
        }

        XCTAssertGreaterThan(storeClient.productRequestCount, 0)
    }

    func testOpeningTeamURLUpdatesSelectedGameAndMountedDestination() async throws {
        let cases: [(input: String, game: Game, opensTeams: Bool)] = [
            ("pikadex://teams?game=shield", .shield, true),
            ("pikadex://teams", .sword, true),
            ("pikadex://teams?game=", .sword, true),
            ("pikadex://teams?game=not-a-game", .sword, true),
            ("https://teams?game=shield", .sword, false),
            ("pikadex://settings/account?game=shield", .shield, false)
        ]

        for testCase in cases {
            let url = try XCTUnwrap(URL(string: testCase.input))
            let defaults = IsolatedUserDefaults()
            defer { defaults.cleanUp() }
            let settings = AppSettings(userDefaults: defaults.defaults)
            settings.currentGame = .sword
            let purchaseHarness = PurchasedProductStateTestHarness()
            defer { purchaseHarness.cleanUp() }
            let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
            let scope = AppDependencyScope(storeClientReference: StoreClientReference(TestStoreClient()))
            let recorder = AdaptiveContinuityRecorder()
            let seedMounted = recorder.expectRouteIdentity(generation: 0, identity: .tab(.natures))
            var rootActions: ContentViewRootActions?
            let probe = ContentViewContinuityProbe(
                transitionGeneration: { recorder.generation },
                onRootActionsReady: { actions in
                    guard rootActions == nil else { return }
                    rootActions = actions
                    Task { @MainActor in
                        await Task.yield()
                        actions.setNavigationPath([.tab(.types), .tab(.natures)])
                    }
                },
                onNavigationDestination: recorder.recordRouteIdentity
            )
            let root = scope.rootView(
                appSettings: settings,
                purchasedProductState: purchaseHarness.state,
                teamStore: teamStore,
                persistenceStores: try PersistenceBootstrap.makeBundledCatalogForTesting()
            ) {
                ContentView(continuity: probe)
            }
            let hosted = try HostedContentView(rootView: root, size: CGSize(width: 390, height: 844))
            defer { hosted.remove() }
            await fulfillment(of: [seedMounted], timeout: 5)
            let actions = try XCTUnwrap(rootActions)
            let navigation = try XCTUnwrap(actions.navigationOwner as? NavigationStore)
            XCTAssertEqual(navigation.path.count, 2, testCase.input)
            var pathUpdates = 0
            let subscription = navigation.$path.dropFirst().sink { _ in pathUpdates += 1 }
            defer { subscription.cancel() }
            XCTAssertEqual(settings.currentGame, .sword, testCase.input)

            recorder.generation = 1
            let teamsMounted = testCase.opensTeams
                ? recorder.expectRouteIdentity(generation: 1, identity: .tab(.teams))
                : nil
            actions.openURL(url)

            if let teamsMounted {
                await fulfillment(of: [teamsMounted], timeout: 5)
                XCTAssertEqual(navigation.path.count, 1, testCase.input)
            } else {
                XCTAssertEqual(navigation.path.count, 2, testCase.input)
                XCTAssertEqual(pathUpdates, 0, testCase.input)
            }
            XCTAssertEqual(settings.currentGame, testCase.game, testCase.input)
        }
    }

    func testContentViewPreservesOwnedNavigationAndSheetStateAcrossResizing() async throws {
        let isolatedDefaults = IsolatedUserDefaults()
        defer { isolatedDefaults.cleanUp() }
        let settings = AppSettings(userDefaults: isolatedDefaults.defaults)
        settings.currentGame = .shield
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let persistenceStores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let recorder = AdaptiveContinuityRecorder()
        var didConfigureRoot = false
        var didConfigurePokemonList = false
        let pokemonFilter = PokemonFilter(
            game: .shield,
            pokedex: .galar,
            sortBy: .name,
            sortOrder: .descending
        )

        let continuity = ContentViewContinuityProbe(
            transitionGeneration: { recorder.generation },
            onGeometry: recorder.record,
            onRootSnapshot: recorder.record,
            onRootActionsReady: { actions in
                guard !didConfigureRoot else { return }
                didConfigureRoot = true
                Task { @MainActor in
                    await Task.yield()
                    recorder.navigationStore = actions.navigationOwner
                    recorder.sheetState = actions.sheetOwner
                    actions.setNavigationPath([.tab(.pokemon)])
                    actions.presentSheet(.settings)
                }
            },
            onNavigationDestination: recorder.recordRouteIdentity,
            onRootSheetVisibility: recorder.recordSheetVisibility,
            onPokemonListSnapshot: recorder.record,
            onPokemonListActionsReady: { actions in
                if recorder.pokemonListViewModel == nil {
                    recorder.pokemonListViewModel = actions.viewModel
                }
                guard !didConfigurePokemonList else { return }
                didConfigurePokemonList = true
                Task { @MainActor in
                    await Task.yield()
                    actions.setFilter(pokemonFilter)
                    actions.setQuery("Pikachu")
                    actions.selectCaughtTab()
                }
            },
            pokemonListUserDefaults: isolatedDefaults.defaults
        )
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity)
        }
        let compactSize = CGSize(width: 390, height: 844)
        let hostedContent = try HostedContentView(rootView: rootView, size: compactSize)
        let hostingController = hostedContent.hostingController
        let window = hostedContent.window
        let container = hostedContent.container
        let widthConstraint = hostedContent.widthConstraint
        let heightConstraint = hostedContent.heightConstraint
        defer { hostedContent.remove() }

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: .settings,
            selectedGame: .shield
        )
        let initialRoute = recorder.expectRouteIdentity(generation: 0, identity: .tab(.pokemon))
        let initialList = recorder.expectPokemonListSnapshot(
            generation: 0,
            sizeClass: .compact,
            query: "Pikachu",
            selectedTab: .caught,
            filterGame: .shield,
            filterPokedex: .galar,
            sortBy: .name,
            sortOrder: .descending
        )
        let initialSheet = recorder.expectSheetVisibility(true)
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(
            of: [initialRoot, initialRoute, initialList, initialGeometry, initialSheet],
            timeout: 5
        )
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 0)),
            in: hostingController,
            expectedSizeClass: .compact
        )

        let initialNavigationStore = try XCTUnwrap(recorder.navigationStore)
        let initialSheetState = try XCTUnwrap(recorder.sheetState)
        let initialPokemonListViewModel = try XCTUnwrap(recorder.pokemonListViewModel)
        let initialNavigationID = ObjectIdentifier(initialNavigationStore)
        let initialSheetID = ObjectIdentifier(initialSheetState)
        let initialListID = ObjectIdentifier(initialPokemonListViewModel)
        let initialRootGeometry = try XCTUnwrap(recorder.latestGeometry(for: 0))
        let initialSettingsPresentation = try XCTUnwrap(
            hostingController.presentedViewController,
            "The hosted Settings sheet must have a UIKit presentation."
        )
        let initialSettingsPresentationID = ObjectIdentifier(initialSettingsPresentation)

        recorder.generation = 1
        let compactWidthRoot = recorder.expectRootSnapshot(
            generation: 1,
            sizeClass: .compact,
            pathCount: 1,
            sheet: .settings,
            selectedGame: .shield
        )
        let compactWidthRoute = recorder.expectRouteIdentity(generation: 1, identity: .tab(.pokemon))
        let compactWidthList = recorder.expectPokemonListSnapshot(
            generation: 1,
            sizeClass: .compact,
            query: "Pikachu",
            selectedTab: .caught,
            filterGame: .shield,
            filterPokedex: .galar,
            sortBy: .name,
            sortOrder: .descending,
            isFilterPresented: false
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: CGSize(width: 320, height: 844),
            sizeClass: .compact
        )
        let compactWidthGeometry = recorder.expectGeometry(
            generation: 1,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(
            of: [compactWidthRoot, compactWidthRoute, compactWidthList, compactWidthGeometry],
            timeout: 5
        )
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 1)),
            in: hostingController,
            expectedSizeClass: .compact
        )
        let compactWidthRootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 1))
        let compactWidthListSnapshot = try XCTUnwrap(recorder.latestPokemonListSnapshot(for: 1))
        let compactWidthGeometrySnapshot = try XCTUnwrap(recorder.latestGeometry(for: 1))
        XCTAssertEqual(compactWidthGeometrySnapshot.size.width, 320, accuracy: 1)
        XCTAssertGreaterThan(abs(compactWidthGeometrySnapshot.size.width - initialRootGeometry.size.width), 1)
        XCTAssertEqual(compactWidthGeometrySnapshot.size.height, initialRootGeometry.size.height, accuracy: 1)
        XCTAssertEqual(compactWidthGeometrySnapshot.horizontalSizeClass, .compact)
        XCTAssertEqual(compactWidthRootSnapshot.navigationStoreID, initialNavigationID)
        XCTAssertEqual(compactWidthRootSnapshot.sheetStateID, initialSheetID)
        XCTAssertEqual(compactWidthRootSnapshot.navigationPathCount, 1)
        XCTAssertEqual(compactWidthRootSnapshot.presentedSheet, .settings)
        XCTAssertTrue(compactWidthRootSnapshot.isSheetPresented)
        XCTAssertEqual(compactWidthRootSnapshot.selectedGame, .shield)
        XCTAssertEqual(compactWidthListSnapshot.viewModelID, initialListID)
        XCTAssertEqual(compactWidthListSnapshot.query, "Pikachu")
        XCTAssertEqual(compactWidthListSnapshot.selectedTab, .caught)
        XCTAssertEqual(compactWidthListSnapshot.filter.game, .shield)
        XCTAssertEqual(compactWidthListSnapshot.filter.pokedex, .galar)
        XCTAssertEqual(compactWidthListSnapshot.filter.sortBy, .name)
        XCTAssertEqual(compactWidthListSnapshot.filter.sortOrder, .descending)
        XCTAssertFalse(compactWidthListSnapshot.isFilterPresented)
        XCTAssertTrue(recorder.isRootSheetVisible)
        let settingsPresentation = try XCTUnwrap(
            hostingController.presentedViewController,
            "The Settings sheet must remain presented after the compact width change."
        )
        XCTAssertEqual(ObjectIdentifier(settingsPresentation), initialSettingsPresentationID)
        XCTAssertTrue(settingsPresentation.viewIfLoaded?.window === window)
        attachHostedScreenshot(window, named: "Settings sheet compact 320pt", to: self)
        attachHostedLayoutEvidence(
            "host: \(CGSize(width: 320, height: 844))\nroot: size=\(compactWidthGeometrySnapshot.size), frame=\(compactWidthGeometrySnapshot.frame), horizontalSizeClass=\(String(describing: compactWidthGeometrySnapshot.horizontalSizeClass))",
            named: "Compact width-only root geometry",
            to: self
        )

        for (generation, size, sizeClass) in [
            (2, CGSize(width: 1024, height: 768), UserInterfaceSizeClass.regular),
            (3, compactSize, UserInterfaceSizeClass.compact)
        ] {
            recorder.generation = generation
            let rootChanged = recorder.expectRootSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                pathCount: 1,
                sheet: .settings,
                selectedGame: .shield
            )
            let listChanged = recorder.expectPokemonListSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                query: "Pikachu",
                selectedTab: .caught,
                filterGame: .shield,
                filterPokedex: .galar,
                sortBy: .name,
                sortOrder: .descending
            )
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                size: mountedContentSize(in: hostingController)
            )
            await fulfillment(of: [rootChanged, listChanged, geometryChanged], timeout: 5)
            assertMountedContentGeometry(
                try XCTUnwrap(recorder.latestGeometry(for: generation)),
                in: hostingController,
                expectedSizeClass: sizeClass
            )

            let rootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: generation))
            let listSnapshot = try XCTUnwrap(recorder.latestPokemonListSnapshot(for: generation))
            XCTAssertEqual(rootSnapshot.navigationStoreID, initialNavigationID)
            XCTAssertEqual(rootSnapshot.sheetStateID, initialSheetID)
            XCTAssertEqual(rootSnapshot.navigationPathCount, 1)
            XCTAssertEqual(rootSnapshot.presentedSheet, .settings)
            XCTAssertTrue(rootSnapshot.isSheetPresented)
            XCTAssertEqual(rootSnapshot.selectedGame, .shield)
            XCTAssertEqual(listSnapshot.viewModelID, initialListID)
            XCTAssertEqual(listSnapshot.query, "Pikachu")
            XCTAssertEqual(listSnapshot.selectedTab, .caught)
            XCTAssertEqual(listSnapshot.filter.game, .shield)
            XCTAssertEqual(listSnapshot.filter.pokedex, .galar)
            XCTAssertEqual(listSnapshot.filter.sortBy, .name)
            XCTAssertEqual(listSnapshot.filter.sortOrder, .descending)
            XCTAssertTrue(recorder.isRootSheetVisible)
        }
    }

    func testRenderedTextFramesExcludeClippedOrHiddenAncestors() {
        let root = UIView(frame: CGRect(x: 0, y: 0, width: 100, height: 80))
        let container = UIView(frame: CGRect(x: 10, y: 10, width: 40, height: 30))
        container.clipsToBounds = true
        root.addSubview(container)

        let label = UILabel(frame: CGRect(x: 0, y: 0, width: 80, height: 24))
        label.text = "Teams"
        container.addSubview(label)

        XCTAssertTrue(
            visibleRenderedTextFrames(matching: "Teams", in: root, coordinateSpace: root).isEmpty,
            "A label extending beyond a clipping ancestor must not count as fully visible."
        )

        label.frame.size.width = 40
        XCTAssertEqual(
            visibleRenderedTextFrames(matching: "Teams", in: root, coordinateSpace: root),
            [CGRect(x: 10, y: 10, width: 40, height: 24)]
        )

        let fullyVisibleMask = CALayer()
        fullyVisibleMask.frame = container.bounds
        fullyVisibleMask.backgroundColor = UIColor.black.cgColor
        container.layer.mask = fullyVisibleMask
        XCTAssertEqual(
            visibleRenderedTextFrames(matching: "Teams", in: root, coordinateSpace: root),
            [CGRect(x: 10, y: 10, width: 40, height: 24)],
            "A full-bounds mask must not hide text that remains visible."
        )
        container.layer.mask = nil

        container.alpha = 0.01
        XCTAssertTrue(
            visibleRenderedTextFrames(matching: "Teams", in: root, coordinateSpace: root).isEmpty,
            "A transparent ancestor must not count as visible text."
        )

        container.alpha = 1
        container.isHidden = true
        XCTAssertTrue(
            visibleRenderedTextFrames(matching: "Teams", in: root, coordinateSpace: root).isEmpty,
            "A hidden ancestor must not count as visible text."
        )
    }

    func testGeometryWaiterRejectsSnapshotWithStaleHeight() async {
        let recorder = AdaptiveContinuityRecorder()
        let expectedSize = CGSize(width: 320, height: 778)
        let staleSize = CGSize(width: 320, height: 700)
        let waiter = recorder.expectGeometry(
            generation: 2,
            sizeClass: .compact,
            size: expectedSize
        )
        waiter.isInverted = true

        recorder.record(
            ContentViewGeometrySnapshot(
                generation: 2,
                size: staleSize,
                frame: CGRect(origin: .zero, size: staleSize),
                horizontalSizeClass: .compact
            )
        )

        await fulfillment(of: [waiter], timeout: 0.05)
    }

    func testContentViewPreservesTeamMemberEditorValuesAcrossResizing() async throws {
        func assertPaddedCellFitsViewport(
            frame: CGRect,
            size: CGSize,
            viewportFrame: CGRect,
            viewportWidth: CGFloat,
            name: String
        ) {
            XCTAssertEqual(size.width, viewportWidth - 32, accuracy: 1, "\(name) should keep 16-point side padding.")
            XCTAssertGreaterThanOrEqual(frame.minX, viewportFrame.minX, "\(name) should start inside the viewport.")
            XCTAssertLessThanOrEqual(frame.maxX, viewportFrame.maxX, "\(name) should end inside the viewport.")
            XCTAssertGreaterThanOrEqual(frame.minX - viewportFrame.minX, 15, "\(name) should keep its leading inset.")
            XCTAssertGreaterThanOrEqual(viewportFrame.maxX - frame.maxX, 15, "\(name) should keep its trailing inset.")
            XCTAssertGreaterThanOrEqual(size.height, 44, "\(name) should retain a 44-point hit target.")
        }

        let isolatedDefaults = IsolatedUserDefaults()
        defer { isolatedDefaults.cleanUp() }
        let settings = AppSettings(userDefaults: isolatedDefaults.defaults)
        settings.currentGame = .sword
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let persistenceStores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let pikachuForm = try XCTUnwrap(
            try persistenceStores.pokedex.fetch(
                PokemonDetailForm.self,
                filter: PokemonDetailFormFilter(
                    pokemonName: "Pikachu",
                    formName: "Pikachu",
                    game: .sword
                )
            ).first,
            "The bundled catalog must contain the Pikachu Sword form used by this editor test."
        )
        XCTAssertEqual(pikachuForm.pokemonName, "Pikachu")
        XCTAssertEqual(pikachuForm.name, "Pikachu")
        XCTAssertEqual(pikachuForm.game, .sword)
        let editedAbility = try XCTUnwrap(pikachuForm.primaryAbility)
        let editedMove = try XCTUnwrap(
            try persistenceStores.pokedex.fetch(
                Move.self,
                filter: MoveFilter(game: .sword, query: .exact("Thunder Shock"))
            ).first,
            "The bundled catalog must contain the Pikachu move selected in the mounted editor."
        )

        let teamID = UUID(uuidString: "00000000-0000-0000-0000-000000000024")!
        let memberID = UUID(uuidString: "00000000-0000-0000-0000-000000000241")!
        let secondMemberID = UUID(uuidString: "00000000-0000-0000-0000-000000000242")!
        let secondTeamID = UUID(uuidString: "00000000-0000-0000-0000-000000000025")!
        let secondTeamMemberID = UUID(uuidString: "00000000-0000-0000-0000-000000000251")!
        let thirdMemberID = UUID(uuidString: "00000000-0000-0000-0000-000000000252")!
        let member = makeTeamMember(
            form: pikachuForm,
            id: memberID,
            nickname: "Starting nickname",
            level: 61
        )
        let secondMember = makeTeamMember(
            form: pikachuForm,
            id: secondMemberID,
            nickname: "Second member",
            level: 72
        )
        let team = Team(
            name: "Continuity",
            members: [member, secondMember],
            internalID: teamID
        )
        let otherTeam = Team(
            name: "Other team",
            members: [
                makeTeamMember(form: pikachuForm, id: secondTeamMemberID, nickname: "Third member", level: 54),
                makeTeamMember(form: pikachuForm, id: thirdMemberID, nickname: "Fourth member", level: 63)
            ],
            internalID: secondTeamID
        )
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        teamStore.setTeams([team, otherTeam], forGame: .sword)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let editedNickname = "Resized draft"
        let editedLevel = 47.0
        let recorder = AdaptiveContinuityRecorder()
        var didConfigureRoot = false
        var allowNavigationActions = true
        var allowEditorBindingCapture = true
        var editorBackActionExpectation: XCTestExpectation?
        var openTeamAction: ((UUID) -> Void)?
        var openMemberAction: ((UUID) -> Void)?
        var presentEditorAction: (() -> Void)?
        var dismissEditorAction: (() -> Void)?
        var editorNicknameBinding: Binding<String>?
        var editorLevelBinding: Binding<Double>?
        var editorAbilityBinding: Binding<Ability?>?
        var editorMoveBinding: Binding<Move?>?
        var didCaptureTeamListOwner = false
        var didCaptureTeamViewOwner = false
        var didCaptureMemberOwner = false
        var didCaptureEditorOwner = false
        var didFulfillSavedEditedMember = false
        let savedEditedMember = expectation(description: "Mounted editor selections publish to the isolated team store")
        let teamStoreObservation = teamStore.teams.sink { teams in
            let savedMember = teams[.sword]?
                .first(where: { $0.internalID == teamID })?
                .members.first(where: { $0.internalID == memberID })
            if savedMember?.nickname == editedNickname
                && savedMember?.level == Int(editedLevel)
                && savedMember?.ability == editedAbility.name
                && savedMember?.move1 == editedMove.name
                && !didFulfillSavedEditedMember {
                didFulfillSavedEditedMember = true
                savedEditedMember.fulfill()
            }
        }
        defer { teamStoreObservation.cancel() }

        let continuity = ContentViewContinuityProbe(
            transitionGeneration: { recorder.generation },
            onGeometry: recorder.record,
            onRootSnapshot: recorder.record,
            onRootActionsReady: { actions in
                guard !didConfigureRoot else { return }
                didConfigureRoot = true
                recorder.navigationStore = actions.navigationOwner
                recorder.sheetState = actions.sheetOwner
                actions.setNavigationPath([.tab(.teams)])
            },
            onNavigationDestination: recorder.recordRouteIdentity,
            onTeamListSnapshot: recorder.record,
            onTeamListActionsReady: { actions in
                if !didCaptureTeamListOwner {
                    didCaptureTeamListOwner = true
                    recorder.teamListViewModel = actions.viewModel
                }
                if allowNavigationActions,
                   actions.viewModel.sections.flatMap(\.teams).contains(where: { $0.team.internalID == teamID }) {
                    openTeamAction = actions.openTeam
                }
            },
            onTeamListCellGeometry: recorder.record,
            onTeamViewSnapshot: recorder.record,
            onTeamViewActionsReady: { actions in
                if !didCaptureTeamViewOwner {
                    didCaptureTeamViewOwner = true
                    recorder.teamViewModel = actions.viewModel
                }
                if allowNavigationActions,
                   actions.viewModel.members.contains(where: { $0.teamMember.internalID == memberID }) {
                    openMemberAction = actions.openMember
                }
            },
            onTeamViewCellGeometry: recorder.record,
            onTeamMemberSnapshot: recorder.record,
            onTeamMemberActionsReady: { actions in
                if !didCaptureMemberOwner {
                    didCaptureMemberOwner = true
                    recorder.teamMemberViewModel = actions.viewModel
                }
                if allowNavigationActions {
                    presentEditorAction = actions.presentEditor
                    dismissEditorAction = actions.dismissEditor
                } else if let backActionExpectation = editorBackActionExpectation,
                          let currentSnapshot = recorder.latestTeamMemberSnapshot(for: recorder.generation),
                          currentSnapshot.horizontalSizeClass == .compact,
                          currentSnapshot.viewModelID == ObjectIdentifier(actions.viewModel) {
                    dismissEditorAction = actions.dismissEditor
                    backActionExpectation.fulfill()
                    editorBackActionExpectation = nil
                }
            },
            onTeamMemberEditorVisibility: recorder.recordTeamMemberEditorVisibility,
            onTeamMemberEditorSnapshot: recorder.record,
            onTeamMemberEditorActionsReady: { actions in
                if !didCaptureEditorOwner {
                    didCaptureEditorOwner = true
                    recorder.teamMemberEditorViewModel = actions.viewModel
                }
                guard allowEditorBindingCapture, editorNicknameBinding == nil else { return }
                editorNicknameBinding = actions.nickname
                editorLevelBinding = actions.level
                editorAbilityBinding = actions.ability
                editorMoveBinding = actions.move1
            }
        )
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity)
        }
        let compactSize = CGSize(width: 320, height: 844)
        let hostedContent = try HostedContentView(rootView: rootView, size: compactSize)
        let hostingController = hostedContent.hostingController
        let window = hostedContent.window
        let container = hostedContent.container
        let widthConstraint = hostedContent.widthConstraint
        let heightConstraint = hostedContent.heightConstraint
        defer { hostedContent.remove() }

        let teamListRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil,
            selectedGame: .sword
        )
        let visibleTeamList = recorder.expectTeamListSnapshot(
            generation: 0,
            sizeClass: .compact,
            game: .sword,
            teamID: teamID
        )
        let visibleTeamCell = recorder.expectTeamListCellGeometry(
            generation: 0,
            sizeClass: .compact,
            teamID: teamID
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let initialGeometryObservation = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(
            of: [teamListRoot, visibleTeamList, visibleTeamCell, initialGeometryObservation],
            timeout: 10
        )
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 0)),
            in: hostingController,
            expectedSizeClass: .compact
        )
        guard await waitForHostedAnimationsToSettle(in: hostingController.view) else {
            XCTFail("The TeamList push did not settle before its compact geometry was captured.")
            return
        }
        let narrowTeamCell = try XCTUnwrap(recorder.latestTeamListCellGeometry(for: 0, teamID: teamID))
        let narrowRootGeometry = try XCTUnwrap(recorder.latestGeometry(for: 0))
        let initialMountedRootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 0))
        let initialNavigationStoreID = initialMountedRootSnapshot.navigationStoreID
        let initialSheetStateID = initialMountedRootSnapshot.sheetStateID
        XCTAssertEqual(narrowRootGeometry.size.width, compactSize.width, accuracy: 1)
        XCTAssertGreaterThan(narrowRootGeometry.size.height, 0)
        XCTAssertEqual(narrowRootGeometry.frame.size, narrowRootGeometry.size)
        XCTAssertEqual(narrowRootGeometry.horizontalSizeClass, .compact)
        XCTAssertGreaterThanOrEqual(narrowTeamCell.frame.minY, narrowRootGeometry.frame.minY)
        XCTAssertLessThanOrEqual(narrowTeamCell.frame.maxY, narrowRootGeometry.frame.maxY)
        assertPaddedCellFitsViewport(
            frame: narrowTeamCell.frame,
            size: narrowTeamCell.size,
            viewportFrame: narrowRootGeometry.frame,
            viewportWidth: compactSize.width,
            name: "TeamList cell at 320 points"
        )
        let hostingView = try XCTUnwrap(hostingController.view)
        let hostingSafeAreaFrame = hostingView.safeAreaLayoutGuide.layoutFrame
        let hostingSafeAreaFrameInWindow = hostingView.convert(hostingSafeAreaFrame, to: window)
        XCTAssertEqual(narrowRootGeometry.frame.minX, hostingSafeAreaFrameInWindow.minX, accuracy: 1)
        XCTAssertEqual(narrowRootGeometry.frame.minY, hostingSafeAreaFrameInWindow.minY, accuracy: 1)
        XCTAssertEqual(narrowRootGeometry.frame.width, hostingSafeAreaFrameInWindow.width, accuracy: 1)
        XCTAssertEqual(narrowRootGeometry.frame.height, hostingSafeAreaFrameInWindow.height, accuracy: 1)

        let navigationTitleFrame = try XCTUnwrap(
            visibleRenderedTextFrames(
                matching: "Teams",
                in: hostingView,
                coordinateSpace: hostingView
            ).max(by: { $0.maxY < $1.maxY })
        )
        // The root snapshot maps TeamList's global frame into the host's safe-area coordinates.
        let teamCellFrameInHostingView = narrowTeamCell.frame.offsetBy(
            dx: hostingSafeAreaFrame.minX - narrowRootGeometry.frame.minX,
            dy: hostingSafeAreaFrame.minY - narrowRootGeometry.frame.minY
        )
        XCTAssertLessThanOrEqual(
            navigationTitleFrame.maxY,
            teamCellFrameInHostingView.minY + 1,
            "The compact TeamList navigation title must clear the first rendered team card."
        )
        attachHostedScreenshot(hostingController.view, named: "TeamList compact 320pt", to: self)
        XCTAssertTrue(recorder.navigationDestinationIdentities.contains(.tab(.teams)))

        let teamDestination = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 2,
            sheet: nil,
            selectedGame: .sword
        )
        let visibleTeam = recorder.expectTeamViewSnapshot(
            generation: 0,
            sizeClass: .compact,
            game: .sword,
            teamID: teamID,
            memberID: memberID
        )
        do {
            let openTeam = try XCTUnwrap(openTeamAction)
            openTeamAction = nil
            openTeam(teamID)
        }
        await fulfillment(of: [teamDestination, visibleTeam], timeout: 10)
        let visibleMemberCell = recorder.expectTeamViewCellGeometry(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID
        )
        await fulfillment(of: [visibleMemberCell], timeout: 5)
        guard await waitForHostedAnimationsToSettle(in: hostingController.view) else {
            XCTFail("The TeamView push did not settle before its compact geometry was captured.")
            return
        }
        attachHostedScreenshot(hostingController.view, named: "TeamView compact 320pt", to: self)
        let mountedTeamViewModelID = ObjectIdentifier(try XCTUnwrap(recorder.teamViewModel))
        let mountedMemberPokemonFormName = (recorder.teamViewModel as? TeamViewModel)?
            .members.first(where: { $0.teamMember.internalID == memberID })?
            .pokemonForm.name
        XCTAssertEqual(mountedMemberPokemonFormName, "Pikachu")
        XCTAssertTrue(recorder.navigationDestinationIdentities.contains(
            .team(game: .sword, teamID: teamID, viewModelID: mountedTeamViewModelID)
        ))
        let narrowMemberCell = try XCTUnwrap(recorder.latestTeamViewCellGeometry(for: 0, memberID: memberID))
        XCTAssertGreaterThanOrEqual(narrowMemberCell.frame.minY, narrowRootGeometry.frame.minY)
        XCTAssertLessThanOrEqual(narrowMemberCell.frame.maxY, narrowRootGeometry.frame.maxY)
        assertPaddedCellFitsViewport(
            frame: narrowMemberCell.frame,
            size: narrowMemberCell.size,
            viewportFrame: narrowRootGeometry.frame,
            viewportWidth: compactSize.width,
            name: "TeamView member cell at 320 points"
        )
        attachHostedLayoutEvidence(
            """
            host: \(compactSize)
            dynamicType: \(hostingController.view.traitCollection.preferredContentSizeCategory.rawValue)
            root: size=\(narrowRootGeometry.size), frame=\(narrowRootGeometry.frame), horizontalSizeClass=\(String(describing: narrowRootGeometry.horizontalSizeClass))
            UIKit safe area: local=\(hostingSafeAreaFrame), window=\(hostingSafeAreaFrameInWindow)
            TeamList cell: size=\(narrowTeamCell.size), frame=\(narrowTeamCell.frame)
            TeamView member cell: size=\(narrowMemberCell.size), frame=\(narrowMemberCell.frame)
            """,
            named: "320-point team layout measurements",
            to: self
        )
        let memberDestination = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 3,
            sheet: nil,
            selectedGame: .sword
        )
        let visibleMember = recorder.expectTeamMemberSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: "Starting nickname",
            level: 61,
            isEditorPresented: false
        )
        do {
            let openMember = try XCTUnwrap(openMemberAction)
            openMemberAction = nil
            openMember(memberID)
        }
        await fulfillment(of: [memberDestination, visibleMember], timeout: 10)
        guard await waitForHostedAnimationsToSettle(in: hostingController.view) else {
            XCTFail("The TeamMemberView push did not settle before Edit was activated.")
            return
        }
        let mountedMemberViewModelID = ObjectIdentifier(try XCTUnwrap(recorder.teamMemberViewModel))
        XCTAssertTrue(recorder.navigationDestinationIdentities.contains(
            .teamMember(
                game: .sword,
                teamID: teamID,
                memberID: memberID,
                viewModelID: mountedMemberViewModelID
            )
        ))
        attachHostedScreenshot(hostingController.view, named: "TeamMemberView before Edit", to: self)

        let editorPresented = recorder.expectTeamMemberEditorVisibility(true)
        let presentedMember = recorder.expectTeamMemberSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: "Starting nickname",
            level: 61,
            isEditorPresented: true
        )
        do {
            let presentEditor = try XCTUnwrap(presentEditorAction)
            presentEditorAction = nil
            presentEditor()
        }
        await fulfillment(of: [editorPresented, presentedMember], timeout: 10)
        do {
            let nicknameBinding = try XCTUnwrap(editorNicknameBinding)
            let levelBinding = try XCTUnwrap(editorLevelBinding)
            let abilityBinding = try XCTUnwrap(editorAbilityBinding)
            let moveBinding = try XCTUnwrap(editorMoveBinding)
            allowEditorBindingCapture = false
            nicknameBinding.wrappedValue = editedNickname
            levelBinding.wrappedValue = editedLevel
            abilityBinding.wrappedValue = editedAbility
            moveBinding.wrappedValue = editedMove
        }
        editorNicknameBinding = nil
        editorLevelBinding = nil
        editorAbilityBinding = nil
        editorMoveBinding = nil

        let editedMember = recorder.expectTeamMemberSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: editedNickname,
            level: editedLevel,
            isEditorPresented: true
        )
        let editedEditor = recorder.expectTeamMemberEditorSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: editedNickname,
            level: editedLevel
        )
        await fulfillment(of: [editedMember, editedEditor, savedEditedMember], timeout: 10)
        XCTAssertEqual(
            (recorder.teamMemberViewModel as? TeamMemberViewModel)?.ability?.name,
            editedAbility.name
        )
        XCTAssertEqual((recorder.teamMemberViewModel as? TeamMemberViewModel)?.move1?.name, editedMove.name)

        let editorDismissedBeforeResize = recorder.expectTeamMemberEditorVisibility(false)
        let memberAfterEditorBack = recorder.expectTeamMemberSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: editedNickname,
            level: editedLevel,
            isEditorPresented: false
        )
        do {
            let dismissEditor = try XCTUnwrap(dismissEditorAction)
            dismissEditorAction = nil
            dismissEditor()
        }
        await fulfillment(of: [editorDismissedBeforeResize, memberAfterEditorBack], timeout: 10)

        let editorReopened = recorder.expectTeamMemberEditorVisibility(true)
        let memberAfterEdit = recorder.expectTeamMemberSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: editedNickname,
            level: editedLevel,
            isEditorPresented: true
        )
        do {
            let presentEditor = try XCTUnwrap(presentEditorAction)
            presentEditorAction = nil
            presentEditor()
        }
        await fulfillment(of: [editorReopened, memberAfterEdit], timeout: 10)

        allowNavigationActions = false
        openTeamAction = nil
        openMemberAction = nil
        presentEditorAction = nil
        dismissEditorAction = nil
        editorNicknameBinding = nil
        editorLevelBinding = nil
        editorAbilityBinding = nil
        editorMoveBinding = nil

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 3,
            sheet: nil,
            selectedGame: .sword
        )
        let initialTeamList = recorder.expectTeamListSnapshot(
            generation: 0,
            sizeClass: .compact,
            game: .sword,
            teamID: teamID
        )
        let initialTeamView = recorder.expectTeamViewSnapshot(
            generation: 0,
            sizeClass: .compact,
            game: .sword,
            teamID: teamID,
            memberID: memberID
        )
        let initialMember = recorder.expectTeamMemberSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: editedNickname,
            level: editedLevel,
            isEditorPresented: true
        )
        let initialEditor = recorder.expectTeamMemberEditorSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: editedNickname,
            level: editedLevel
        )
        let initialTeamCell = recorder.expectTeamListCellGeometry(
            generation: 0,
            sizeClass: .compact,
            teamID: teamID
        )
        let initialMemberCell = recorder.expectTeamViewCellGeometry(
            generation: 0,
            sizeClass: .compact,
            memberID: memberID
        )
        let editorVisible = recorder.expectTeamMemberEditorVisibility(true)
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(
            of: [
                initialRoot,
                initialTeamList,
                initialTeamView,
                initialMember,
                initialEditor,
                initialGeometry,
                initialTeamCell,
                initialMemberCell,
                editorVisible
            ],
            timeout: 10
        )
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 0)),
            in: hostingController,
            expectedSizeClass: .compact
        )

        let initialRootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 0))
        let initialTeamListSnapshot = try XCTUnwrap(recorder.latestTeamListSnapshot(for: 0))
        let initialTeamViewSnapshot = try XCTUnwrap(recorder.latestTeamViewSnapshot(for: 0))
        let initialMemberSnapshot = try XCTUnwrap(recorder.latestTeamMemberSnapshot(for: 0))
        let initialEditorSnapshot = try XCTUnwrap(recorder.latestTeamMemberEditorSnapshot(for: 0))
        let initialRootGeometry = try XCTUnwrap(recorder.latestGeometry(for: 0))
        let initialTeamCellSnapshot = try XCTUnwrap(recorder.latestTeamListCellGeometry(for: 0, teamID: teamID))
        let initialMemberCellSnapshot = try XCTUnwrap(recorder.latestTeamViewCellGeometry(for: 0, memberID: memberID))
        let initialNavigationID = initialRootSnapshot.navigationStoreID
        let initialSheetID = initialRootSnapshot.sheetStateID
        let initialTeamListID = initialTeamListSnapshot.viewModelID
        let initialTeamViewID = initialTeamViewSnapshot.viewModelID
        let initialViewModelID = initialMemberSnapshot.viewModelID
        XCTAssertEqual(initialRootSnapshot.navigationPathCount, 3)
        XCTAssertTrue(recorder.navigationDestinationIdentities.contains(.tab(.teams)))
        XCTAssertTrue(recorder.navigationDestinationIdentities.contains(
            .team(game: .sword, teamID: teamID, viewModelID: initialTeamViewID)
        ))
        XCTAssertTrue(recorder.navigationDestinationIdentities.contains(
            .teamMember(
                game: .sword,
                teamID: teamID,
                memberID: memberID,
                viewModelID: initialViewModelID
            )
        ))
        XCTAssertEqual(initialTeamListSnapshot.teamIDs.count, 2)
        XCTAssertEqual(initialTeamViewSnapshot.teamID, teamID)
        XCTAssertEqual(initialTeamViewSnapshot.memberIDs.count, 2)
        XCTAssertEqual(initialEditorSnapshot.viewModelID, initialViewModelID)
        XCTAssertTrue(recorder.isTeamMemberEditorVisible)
        XCTAssertEqual(initialTeamCellSnapshot.viewModelID, initialTeamListID)
        XCTAssertEqual(initialTeamCellSnapshot.game, .sword)
        XCTAssertEqual(initialTeamCellSnapshot.teamID, teamID)
        XCTAssertEqual(initialMemberCellSnapshot.viewModelID, initialTeamViewID)
        XCTAssertEqual(initialMemberCellSnapshot.game, .sword)
        XCTAssertEqual(initialMemberCellSnapshot.teamID, teamID)
        XCTAssertEqual(initialMemberCellSnapshot.memberID, memberID)
        XCTAssertGreaterThanOrEqual(initialTeamCellSnapshot.size.height, 44)
        XCTAssertGreaterThanOrEqual(initialMemberCellSnapshot.size.height, 44)
        XCTAssertGreaterThanOrEqual(initialTeamCellSnapshot.frame.minX, 0)
        XCTAssertLessThanOrEqual(initialTeamCellSnapshot.frame.maxX, compactSize.width)
        XCTAssertGreaterThanOrEqual(initialMemberCellSnapshot.frame.minX, 0)
        XCTAssertLessThanOrEqual(initialMemberCellSnapshot.frame.maxX, compactSize.width)
        XCTAssertNotNil(recorder.teamListViewModel)
        XCTAssertNotNil(recorder.teamViewModel)
        XCTAssertNotNil(recorder.teamMemberViewModel)
        XCTAssertNotNil(recorder.teamMemberEditorViewModel)

        for (generation, size, sizeClass) in [
            (1, CGSize(width: 1024, height: 768), UserInterfaceSizeClass.regular),
            (2, compactSize, UserInterfaceSizeClass.compact)
        ] {
            recorder.generation = generation
            let memberRouteIdentity = ContentViewRouteIdentity.teamMember(
                game: .sword,
                teamID: teamID,
                memberID: memberID,
                viewModelID: initialViewModelID
            )
            let memberRouteIdentityChanged = recorder.expectRouteIdentity(
                generation: generation,
                identity: memberRouteIdentity
            )
            let rootChanged = recorder.expectRootSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                pathCount: 3,
                sheet: nil,
                selectedGame: .sword
            )
            let memberChanged = recorder.expectTeamMemberSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                memberID: memberID,
                game: .sword,
                nickname: editedNickname,
                level: editedLevel,
                isEditorPresented: true
            )
            let editorChanged = recorder.expectTeamMemberEditorSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                memberID: memberID,
                game: .sword,
                nickname: editedNickname,
                level: editedLevel
            )
            XCTAssertNil(dismissEditorAction, "An editor action from before resizing must not be retained.")
            var transitionExpectations = [
                rootChanged,
                memberChanged,
                editorChanged,
                memberRouteIdentityChanged
            ]
            if generation == 2 {
                let freshBackAction = expectation(
                    description: "The resized TeamMemberView publishes its current Back action"
                )
                editorBackActionExpectation = freshBackAction
                transitionExpectations.append(freshBackAction)
            }
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                size: mountedContentSize(in: hostingController)
            )
            transitionExpectations.append(geometryChanged)
            await fulfillment(of: transitionExpectations, timeout: 10)
            assertMountedContentGeometry(
                try XCTUnwrap(recorder.latestGeometry(for: generation)),
                in: hostingController,
                expectedSizeClass: sizeClass
            )
            XCTAssertNil(openTeamAction)
            XCTAssertNil(openMemberAction)
            XCTAssertNil(presentEditorAction)
            if generation == 1 {
                XCTAssertNil(dismissEditorAction)
            } else {
                XCTAssertNotNil(dismissEditorAction, "The final mounted editor should publish a fresh Back action.")
            }
            XCTAssertNil(editorNicknameBinding)
            XCTAssertNil(editorLevelBinding)
            XCTAssertNil(editorAbilityBinding)
            XCTAssertNil(editorMoveBinding)

            let rootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: generation))
            let memberSnapshot = try XCTUnwrap(recorder.latestTeamMemberSnapshot(for: generation))
            let editorSnapshot = try XCTUnwrap(recorder.latestTeamMemberEditorSnapshot(for: generation))
            XCTAssertEqual(rootSnapshot.navigationStoreID, initialNavigationID)
            XCTAssertEqual(rootSnapshot.sheetStateID, initialSheetID)
            XCTAssertEqual(rootSnapshot.navigationPathCount, 3)
            XCTAssertEqual(rootSnapshot.selectedGame, .sword)
            XCTAssertEqual(ObjectIdentifier(try XCTUnwrap(recorder.teamListViewModel)), initialTeamListID)
            XCTAssertEqual(ObjectIdentifier(try XCTUnwrap(recorder.teamViewModel)), initialTeamViewID)
            XCTAssertEqual(memberSnapshot.viewModelID, initialViewModelID)
            XCTAssertEqual(memberSnapshot.memberID, memberID)
            XCTAssertEqual(memberSnapshot.game, .sword)
            XCTAssertEqual(memberSnapshot.pokemonName, "Pikachu")
            XCTAssertEqual(memberSnapshot.formName, "Pikachu")
            XCTAssertEqual(memberSnapshot.nickname, editedNickname)
            XCTAssertEqual(memberSnapshot.level, editedLevel)
            XCTAssertTrue(memberSnapshot.isEditorPresented)
            XCTAssertEqual(
                (recorder.teamMemberViewModel as? TeamMemberViewModel)?.ability?.name,
                editedAbility.name
            )
            XCTAssertEqual(
                (recorder.teamMemberViewModel as? TeamMemberViewModel)?.move1?.name,
                editedMove.name
            )
            XCTAssertEqual(editorSnapshot.viewModelID, initialViewModelID)
            XCTAssertEqual(editorSnapshot.memberID, memberID)
            XCTAssertEqual(editorSnapshot.nickname, editedNickname)
            XCTAssertEqual(editorSnapshot.level, editedLevel)
            XCTAssertTrue(recorder.isTeamMemberEditorVisible)
            XCTAssertEqual(ObjectIdentifier(try XCTUnwrap(recorder.teamMemberViewModel)), initialViewModelID)
            XCTAssertEqual(ObjectIdentifier(try XCTUnwrap(recorder.teamMemberEditorViewModel)), initialViewModelID)
            let geometry = try XCTUnwrap(recorder.latestGeometry(for: generation))
            XCTAssertEqual(geometry.size.width, size.width, accuracy: 1)
            XCTAssertGreaterThan(geometry.size.height, 0)
            XCTAssertEqual(geometry.frame.size, geometry.size)
            XCTAssertEqual(geometry.horizontalSizeClass, sizeClass)
            if generation == 1 {
                XCTAssertGreaterThan(abs(geometry.size.height - initialRootGeometry.size.height), 1)
            }
            if generation == 2 {
                XCTAssertEqual(geometry.size, narrowRootGeometry.size)
            }
            attachHostedLayoutEvidence(
                "host: \(size)\ndynamicType: \(hostingController.view.traitCollection.preferredContentSizeCategory.rawValue)\nroot: size=\(geometry.size), frame=\(geometry.frame), horizontalSizeClass=\(String(describing: geometry.horizontalSizeClass))",
                named: "Team editor transition \(generation) geometry",
                to: self
            )
        }

        recorder.generation = 3
        let editorDismissed = recorder.expectTeamMemberEditorVisibility(false)
        let memberAfterResizeBack = recorder.expectTeamMemberSnapshot(
            generation: 3,
            sizeClass: .compact,
            memberID: memberID,
            game: .sword,
            nickname: editedNickname,
            level: editedLevel,
            isEditorPresented: false
        )
        let dismissEditorAfterResize = try XCTUnwrap(dismissEditorAction)
        dismissEditorAction = nil
        dismissEditorAfterResize()
        await fulfillment(of: [editorDismissed, memberAfterResizeBack], timeout: 5)
        let memberAfterBackSnapshot = try XCTUnwrap(recorder.latestTeamMemberSnapshot(for: 3))
        let mountedNavigationStore = try XCTUnwrap(recorder.navigationStore as? NavigationStore)
        XCTAssertEqual(mountedNavigationStore.path.count, 3)
        XCTAssertEqual(memberAfterBackSnapshot.viewModelID, initialViewModelID)
        XCTAssertEqual(memberAfterBackSnapshot.memberID, memberID)
        XCTAssertEqual(memberAfterBackSnapshot.nickname, editedNickname)
        XCTAssertEqual(memberAfterBackSnapshot.level, editedLevel)
        XCTAssertFalse(memberAfterBackSnapshot.isEditorPresented)
        XCTAssertEqual((recorder.teamMemberViewModel as? TeamMemberViewModel)?.ability?.name, editedAbility.name)
        XCTAssertEqual((recorder.teamMemberViewModel as? TeamMemberViewModel)?.move1?.name, editedMove.name)
        XCTAssertTrue(recorder.navigationDestinationIdentities.contains(
            .teamMember(
                game: .sword,
                teamID: teamID,
                memberID: memberID,
                viewModelID: initialViewModelID
            )
        ))

        recorder.generation = 4
        let teamViewRestored = recorder.expectTeamViewSnapshot(
            generation: 4,
            sizeClass: .compact,
            game: .sword,
            teamID: teamID,
            memberID: memberID
        )
        let teamViewRoot = recorder.expectRootSnapshot(
            generation: 4,
            sizeClass: .compact,
            pathCount: 2,
            sheet: nil,
            selectedGame: .sword
        )
        let teamViewRouteIdentityChanged = recorder.expectRouteIdentity(
            generation: 4,
            identity: .team(game: .sword, teamID: teamID, viewModelID: initialTeamViewID)
        )
        let restoredTeamViewCell = recorder.expectTeamViewCellGeometry(
            generation: 4,
            sizeClass: .compact,
            memberID: memberID
        )
        allowNavigationActions = true
        withAnimation {
            mountedNavigationStore.path.removeLast()
        }
        await fulfillment(
            of: [teamViewRestored, teamViewRoot, teamViewRouteIdentityChanged, restoredTeamViewCell],
            timeout: 5
        )
        guard await waitForHostedAnimationsToSettle(in: hostingController.view) else {
            XCTFail("The TeamView return did not settle before its narrow layout was measured.")
            return
        }
        XCTAssertEqual(mountedNavigationStore.path.count, 2)
        let restoredTeamView = try XCTUnwrap(recorder.latestTeamViewSnapshot(for: 4))
        XCTAssertEqual(restoredTeamView.viewModelID, initialTeamViewID)
        XCTAssertEqual(restoredTeamView.game, .sword)
        XCTAssertEqual(restoredTeamView.teamID, teamID)
        XCTAssertTrue(restoredTeamView.memberIDs.contains(memberID))
        let restoredTeamViewCellAt320 = try XCTUnwrap(
            recorder.latestTeamViewCellGeometry(for: 4, memberID: memberID)
        )
        XCTAssertEqual(restoredTeamViewCellAt320.viewModelID, initialTeamViewID)
        assertPaddedCellFitsViewport(
            frame: restoredTeamViewCellAt320.frame,
            size: restoredTeamViewCellAt320.size,
            viewportFrame: narrowRootGeometry.frame,
            viewportWidth: compactSize.width,
            name: "Restored TeamView member cell at 320 points"
        )

        func verifyReopenedMemberEditor(generation: Int) async throws {
            recorder.generation = generation
            let reopenedMember = recorder.expectTeamMemberSnapshot(
                generation: generation,
                sizeClass: .compact,
                memberID: memberID,
                game: .sword,
                nickname: editedNickname,
                level: editedLevel,
                isEditorPresented: false
            )
            let open = try XCTUnwrap(openMemberAction)
            openMemberAction = nil
            open(memberID)
            await fulfillment(of: [reopenedMember], timeout: 5)

            let editorVisible = recorder.expectTeamMemberEditorVisibility(true)
            let editorValues = recorder.expectTeamMemberEditorSnapshot(
                generation: generation,
                sizeClass: .compact,
                memberID: memberID,
                game: .sword,
                nickname: editedNickname,
                level: editedLevel
            )
            let present = try XCTUnwrap(presentEditorAction)
            presentEditorAction = nil
            present()
            await fulfillment(of: [editorVisible, editorValues], timeout: 5)

            let editorHidden = recorder.expectTeamMemberEditorVisibility(false)
            let dismiss = try XCTUnwrap(dismissEditorAction)
            dismissEditorAction = nil
            dismiss()
            await fulfillment(of: [editorHidden], timeout: 5)
        }

        let retainedTeamModel = try XCTUnwrap(recorder.teamViewModel as? TeamViewModel)
        let retainedMember = try XCTUnwrap(retainedTeamModel.members.first { $0.teamMember.internalID == memberID })
        XCTAssertEqual(ObjectIdentifier(retainedMember), initialViewModelID)
        XCTAssertEqual(retainedMember.teamMember.nickname, editedNickname)
        XCTAssertEqual(retainedMember.level, editedLevel)
        try await verifyReopenedMemberEditor(generation: 8)
        let retainedTeam = recorder.expectTeamViewSnapshot(
            generation: 9, sizeClass: .compact, game: .sword, teamID: teamID, memberID: memberID
        )
        recorder.generation = 9
        mountedNavigationStore.path.removeLast()
        await fulfillment(of: [retainedTeam], timeout: 5)

        let narrowTeamViewSize = CGSize(width: 300, height: 844)
        recorder.generation = 5
        let narrowTeamViewRoot = recorder.expectRootSnapshot(
            generation: 5,
            sizeClass: .compact,
            pathCount: 2,
            sheet: nil,
            selectedGame: .sword
        )
        let narrowTeamViewCell = recorder.expectTeamViewCellGeometry(
            generation: 5,
            sizeClass: .compact,
            memberID: memberID
        )
        let narrowTeamViewRoute = recorder.expectRouteIdentity(
            generation: 5,
            identity: .team(game: .sword, teamID: teamID, viewModelID: initialTeamViewID)
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: narrowTeamViewSize,
            sizeClass: .compact
        )
        let narrowTeamViewGeometry = recorder.expectGeometry(
            generation: 5,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(
            of: [narrowTeamViewRoot, narrowTeamViewGeometry, narrowTeamViewCell, narrowTeamViewRoute],
            timeout: 10
        )
        let narrowTeamViewGeometrySnapshot = try XCTUnwrap(recorder.latestGeometry(for: 5))
        assertMountedContentGeometry(
            narrowTeamViewGeometrySnapshot,
            in: hostingController,
            expectedSizeClass: .compact
        )
        let narrowTeamViewSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 5))
        XCTAssertEqual(narrowTeamViewSnapshot.navigationStoreID, initialNavigationStoreID)
        XCTAssertEqual(narrowTeamViewSnapshot.sheetStateID, initialSheetStateID)
        XCTAssertEqual(narrowTeamViewSnapshot.navigationPathCount, 2)
        let renderedTeamViewCellAt300 = try XCTUnwrap(
            recorder.latestTeamViewCellGeometry(for: 5, memberID: memberID)
        )
        XCTAssertEqual(renderedTeamViewCellAt300.viewModelID, initialTeamViewID)
        let teamViewSafeAreaAt300 = hostingView.safeAreaLayoutGuide.layoutFrame
        let teamViewSafeAreaInWindowAt300 = hostingView.convert(teamViewSafeAreaAt300, to: window)
        XCTAssertEqual(
            narrowTeamViewGeometrySnapshot.frame.minX,
            teamViewSafeAreaInWindowAt300.minX,
            accuracy: 1
        )
        XCTAssertEqual(
            narrowTeamViewGeometrySnapshot.frame.minY,
            teamViewSafeAreaInWindowAt300.minY,
            accuracy: 1
        )
        XCTAssertEqual(
            narrowTeamViewGeometrySnapshot.frame.width,
            teamViewSafeAreaInWindowAt300.width,
            accuracy: 1
        )
        XCTAssertEqual(
            narrowTeamViewGeometrySnapshot.frame.height,
            teamViewSafeAreaInWindowAt300.height,
            accuracy: 1
        )
        assertPaddedCellFitsViewport(
            frame: renderedTeamViewCellAt300.frame,
            size: renderedTeamViewCellAt300.size,
            viewportFrame: teamViewSafeAreaInWindowAt300,
            viewportWidth: teamViewSafeAreaInWindowAt300.width,
            name: "TeamView member cell at 300 points"
        )
        attachHostedLayoutEvidence(
            """
            host: \(narrowTeamViewSize)
            dynamicType: \(hostingView.traitCollection.preferredContentSizeCategory.rawValue)
            root: size=\(narrowTeamViewGeometrySnapshot.size), frame=\(narrowTeamViewGeometrySnapshot.frame), horizontalSizeClass=compact
            UIKit safe area: local=\(teamViewSafeAreaAt300), window=\(teamViewSafeAreaInWindowAt300)
            TeamView member cell: size=\(renderedTeamViewCellAt300.size), frame=\(renderedTeamViewCellAt300.frame)
            """,
            named: "300-point TeamView layout measurements",
            to: self
        )
        attachHostedScreenshot(hostingController.view, named: "TeamView compact 300pt", to: self)

        let narrowTeamListSize = narrowTeamViewSize
        recorder.generation = 6
        let teamListRestored = recorder.expectTeamListSnapshot(
            generation: 6,
            sizeClass: .compact,
            game: .sword,
            teamID: teamID
        )
        let teamListRootReturned = recorder.expectRootSnapshot(
            generation: 6,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil,
            selectedGame: .sword
        )
        let teamListRouteIdentityChanged = recorder.expectRouteIdentity(
            generation: 6,
            identity: .tab(.teams)
        )
        let teamListCellRestored = recorder.expectTeamListCellGeometry(
            generation: 6,
            sizeClass: .compact,
            teamID: teamID
        )
        withAnimation {
            mountedNavigationStore.path.removeLast()
        }
        await fulfillment(
            of: [teamListRestored, teamListRootReturned, teamListRouteIdentityChanged, teamListCellRestored],
            timeout: 5
        )
        guard await waitForHostedAnimationsToSettle(in: hostingController.view) else {
            XCTFail("The TeamList return did not settle at the narrow viewport.")
            return
        }
        XCTAssertEqual(mountedNavigationStore.path.count, 1)
        let restoredTeamList = try XCTUnwrap(recorder.latestTeamListSnapshot(for: 6))
        XCTAssertEqual(restoredTeamList.viewModelID, initialTeamListID)
        XCTAssertEqual(ObjectIdentifier(try XCTUnwrap(recorder.teamListViewModel)), initialTeamListID)
        XCTAssertEqual(restoredTeamList.game, .sword)
        XCTAssertEqual(restoredTeamList.teamIDs, initialTeamListSnapshot.teamIDs)
        let narrowTeamListSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 6))
        XCTAssertEqual(narrowTeamListSnapshot.navigationStoreID, initialNavigationStoreID)
        XCTAssertEqual(narrowTeamListSnapshot.sheetStateID, initialSheetStateID)
        XCTAssertEqual(narrowTeamListSnapshot.navigationPathCount, 1)
        let teamListSafeAreaAt300 = hostingView.safeAreaLayoutGuide.layoutFrame
        let teamListSafeAreaInWindowAt300 = hostingView.convert(teamListSafeAreaAt300, to: window)
        let teamListHostBoundsAt300 = hostingView.bounds
        XCTAssertEqual(teamListHostBoundsAt300.width, narrowTeamListSize.width, accuracy: 1)
        XCTAssertEqual(teamListHostBoundsAt300.height, narrowTeamListSize.height, accuracy: 1)
        XCTAssertEqual(hostingView.traitCollection.horizontalSizeClass, .compact)
        XCTAssertEqual(teamListSafeAreaInWindowAt300.width, narrowTeamListSize.width, accuracy: 1)
        let renderedTeamListCellAt300 = try XCTUnwrap(recorder.latestTeamListCellGeometry(for: 6, teamID: teamID))
        XCTAssertEqual(renderedTeamListCellAt300.viewModelID, initialTeamListID)
        assertPaddedCellFitsViewport(
            frame: renderedTeamListCellAt300.frame,
            size: renderedTeamListCellAt300.size,
            viewportFrame: teamListSafeAreaInWindowAt300,
            viewportWidth: narrowTeamListSize.width,
            name: "TeamList cell at 300 points"
        )
        let teamListCellFrameInHostingViewAt300 = renderedTeamListCellAt300.frame.offsetBy(
            dx: teamListSafeAreaAt300.minX - teamListSafeAreaInWindowAt300.minX,
            dy: teamListSafeAreaAt300.minY - teamListSafeAreaInWindowAt300.minY
        )
        let teamListTitleFrameAt300 = try XCTUnwrap(
            visibleRenderedTextFrames(
                matching: "Teams",
                in: hostingView,
                coordinateSpace: hostingView
            ).max(by: { $0.maxY < $1.maxY })
        )
        XCTAssertLessThanOrEqual(
            teamListTitleFrameAt300.maxY,
            teamListCellFrameInHostingViewAt300.minY + 1,
            "The compact TeamList title must clear the first card at 300 points."
        )
        attachHostedLayoutEvidence(
            """
            host: \(narrowTeamListSize)
            dynamicType: \(hostingView.traitCollection.preferredContentSizeCategory.rawValue)
            SwiftUI root at 300 points: size=\(narrowTeamViewGeometrySnapshot.size), frame=\(narrowTeamViewGeometrySnapshot.frame), horizontalSizeClass=compact
            Current TeamList host bounds: \(teamListHostBoundsAt300), horizontalSizeClass=\(String(describing: hostingView.traitCollection.horizontalSizeClass))
            UIKit safe area: local=\(teamListSafeAreaAt300), window=\(teamListSafeAreaInWindowAt300)
            TeamList cell: size=\(renderedTeamListCellAt300.size), frame=\(renderedTeamListCellAt300.frame)
            TeamList title frame: \(teamListTitleFrameAt300)
            """,
            named: "300-point TeamList layout measurements",
            to: self
        )
        attachHostedScreenshot(hostingController.view, named: "TeamList compact 300pt", to: self)

        let reopenedTeam = recorder.expectTeamViewSnapshot(
            generation: 10, sizeClass: .compact, game: .sword, teamID: teamID, memberID: memberID
        )
        recorder.generation = 10
        let reopenTeam = try XCTUnwrap(openTeamAction)
        openTeamAction = nil
        reopenTeam(teamID)
        await fulfillment(of: [reopenedTeam], timeout: 5)
        try await verifyReopenedMemberEditor(generation: 11)

        recorder.generation = 7
        let home = recorder.expectRootSnapshot(
            generation: 7,
            sizeClass: .compact,
            pathCount: 0,
            sheet: nil,
            selectedGame: .sword
        )
        HomeButton.clearNavigation(in: mountedNavigationStore)
        await fulfillment(of: [home], timeout: 5)
        let homeSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 7))
        XCTAssertEqual(homeSnapshot.navigationPathCount, 0)
        XCTAssertEqual(homeSnapshot.navigationStoreID, initialNavigationStoreID)
    }

    func testContentViewPreservesPokemonFilterPresentationAcrossResizing() async throws {
        let isolatedDefaults = IsolatedUserDefaults()
        defer { isolatedDefaults.cleanUp() }
        let settings = AppSettings(userDefaults: isolatedDefaults.defaults)
        settings.currentGame = .shield
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let persistenceStores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let recorder = AdaptiveContinuityRecorder()
        var didConfigureRoot = false
        var didConfigurePokemonList = false
        var toggleFilterAction: (() -> Void)?
        let filter = PokemonFilter(
            game: .shield,
            pokedex: .galar,
            sortBy: .name,
            sortOrder: .descending
        )

        let continuity = ContentViewContinuityProbe(
            transitionGeneration: { recorder.generation },
            onGeometry: recorder.record,
            onRootSnapshot: recorder.record,
            onRootActionsReady: { actions in
                guard !didConfigureRoot else { return }
                didConfigureRoot = true
                Task { @MainActor in
                    await Task.yield()
                    recorder.navigationStore = actions.navigationOwner
                    recorder.sheetState = actions.sheetOwner
                    actions.setNavigationPath([.tab(.pokemon)])
                }
            },
            onNavigationDestination: recorder.recordRouteIdentity,
            onPokemonListSnapshot: recorder.record,
            onPokemonListActionsReady: { actions in
                if recorder.pokemonListViewModel == nil {
                    recorder.pokemonListViewModel = actions.viewModel
                }
                toggleFilterAction = actions.toggleFilter
                guard !didConfigurePokemonList else { return }
                didConfigurePokemonList = true
                Task { @MainActor in
                    await Task.yield()
                    actions.setFilter(filter)
                    actions.setQuery("Pikachu")
                    actions.selectCaughtTab()
                }
            },
            onPokemonFilterVisibility: recorder.recordPokemonFilterVisibility,
            onPokemonFilterGeometry: recorder.record,
            pokemonListUserDefaults: isolatedDefaults.defaults
        )
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity)
        }
        let compactSize = CGSize(width: 390, height: 844)
        let hostedContent = try HostedContentView(rootView: rootView, size: compactSize)
        let hostingController = hostedContent.hostingController
        let window = hostedContent.window
        let container = hostedContent.container
        let widthConstraint = hostedContent.widthConstraint
        let heightConstraint = hostedContent.heightConstraint
        defer { hostedContent.remove() }

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil,
            selectedGame: .shield
        )
        let initialList = recorder.expectPokemonListSnapshot(
            generation: 0,
            sizeClass: .compact,
            query: "Pikachu",
            selectedTab: .caught,
            filterGame: .shield,
            filterPokedex: .galar,
            sortBy: .name,
            sortOrder: .descending,
            isFilterPresented: false
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(
            of: [initialRoot, initialList, initialGeometry],
            timeout: 10
        )
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 0)),
            in: hostingController,
            expectedSizeClass: .compact
        )

        let initialRootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 0))
        let initialListSnapshot = try XCTUnwrap(recorder.latestPokemonListSnapshot(for: 0))
        let initialRootGeometry = try XCTUnwrap(recorder.latestGeometry(for: 0))
        let initialNavigationID = initialRootSnapshot.navigationStoreID
        let initialSheetID = initialRootSnapshot.sheetStateID
        let initialListID = initialListSnapshot.viewModelID
        XCTAssertNil(initialRootSnapshot.presentedSheet)
        XCTAssertFalse(initialRootSnapshot.isSheetPresented)
        XCTAssertFalse(recorder.isPokemonFilterVisible)
        XCTAssertTrue(recorder.navigationDestinationIdentities.contains(.tab(.pokemon)))
        XCTAssertEqual(initialRootGeometry.size.width, compactSize.width, accuracy: 1)
        XCTAssertGreaterThan(initialRootGeometry.size.height, 0)
        XCTAssertEqual(initialRootGeometry.frame.size, initialRootGeometry.size)
        let filterPresented = recorder.expectPokemonFilterVisibility(true)
        let filterListPresented = recorder.expectPokemonListSnapshot(
            generation: 0,
            sizeClass: .compact,
            query: "Pikachu",
            selectedTab: .caught,
            filterGame: .shield,
            filterPokedex: .galar,
            sortBy: .name,
            sortOrder: .descending,
            isFilterPresented: true
        )
        let initialFilterGeometryObservation = recorder.expectPokemonFilterGeometry(
            generation: 0,
            sizeClass: .compact
        )
        do {
            let toggleFilter = try XCTUnwrap(toggleFilterAction)
            toggleFilterAction = nil
            toggleFilter()
            await fulfillment(of: [filterPresented, filterListPresented, initialFilterGeometryObservation], timeout: 10)
            let filterDismissed = recorder.expectPokemonFilterVisibility(false)
            let filterListDismissed = recorder.expectPokemonListSnapshot(
                generation: 0,
                sizeClass: .compact,
                query: "Pikachu",
                selectedTab: .caught,
                filterGame: .shield,
                filterPokedex: .galar,
                sortBy: .name,
                sortOrder: .descending,
                isFilterPresented: false
            )
            toggleFilter()
            await fulfillment(of: [filterDismissed, filterListDismissed], timeout: 10)
            let filterReopened = recorder.expectPokemonFilterVisibility(true)
            let filterListReopened = recorder.expectPokemonListSnapshot(
                generation: 0,
                sizeClass: .compact,
                query: "Pikachu",
                selectedTab: .caught,
                filterGame: .shield,
                filterPokedex: .galar,
                sortBy: .name,
                sortOrder: .descending,
                isFilterPresented: true
            )
            toggleFilter()
            await fulfillment(of: [filterReopened, filterListReopened], timeout: 10)
        }
        let initialFilterGeometry = try XCTUnwrap(recorder.latestPokemonFilterGeometry(for: 0))
        let initialFilterPresentation = try XCTUnwrap(
            hostingController.presentedViewController,
            "The mounted Pokémon filter sheet must have a UIKit presentation."
        )
        initialFilterPresentation.view.layoutIfNeeded()
        let initialFilterPresentationID = ObjectIdentifier(initialFilterPresentation)
        let initialFilterPresentationContentFrame =
            initialFilterPresentation.view.safeAreaLayoutGuide.layoutFrame
        XCTAssertEqual(initialFilterGeometry.size, initialFilterPresentationContentFrame.size)
        XCTAssertEqual(initialFilterGeometry.horizontalSizeClass, .compact)
        XCTAssertTrue(recorder.isPokemonFilterVisible)
        attachHostedScreenshot(window, named: "Pokémon filter presented compact", to: self)
        attachHostedLayoutEvidence(
            "host: \(compactSize)\ndynamicType: \(hostingController.view.traitCollection.preferredContentSizeCategory.rawValue)\nroot: size=\(initialRootGeometry.size), frame=\(initialRootGeometry.frame), horizontalSizeClass=\(String(describing: initialRootGeometry.horizontalSizeClass))\nfilter: measuredSize=\(initialFilterGeometry.size), presentationContentFrame=\(initialFilterPresentationContentFrame), horizontalSizeClass=\(String(describing: initialFilterGeometry.horizontalSizeClass))",
            named: "Pokémon filter compact geometry",
            to: self
        )

        for (generation, size, sizeClass) in [
            (1, CGSize(width: 1024, height: 768), UserInterfaceSizeClass.regular),
            (2, compactSize, UserInterfaceSizeClass.compact)
        ] {
            recorder.generation = generation
            let rootChanged = recorder.expectRootSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                pathCount: 1,
                sheet: nil,
                selectedGame: .shield
            )
            let listChanged = recorder.expectPokemonListSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                query: "Pikachu",
                selectedTab: .caught,
                filterGame: .shield,
                filterPokedex: .galar,
                sortBy: .name,
                sortOrder: .descending,
                isFilterPresented: true
            )
            let filterGeometryChanged = recorder.expectPokemonFilterGeometry(
                generation: generation,
                sizeClass: sizeClass
            )
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                size: mountedContentSize(in: hostingController)
            )
            await fulfillment(
                of: [rootChanged, listChanged, geometryChanged, filterGeometryChanged],
                timeout: 10
            )
            assertMountedContentGeometry(
                try XCTUnwrap(recorder.latestGeometry(for: generation)),
                in: hostingController,
                expectedSizeClass: sizeClass
            )

            let rootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: generation))
            let listSnapshot = try XCTUnwrap(recorder.latestPokemonListSnapshot(for: generation))
            XCTAssertEqual(rootSnapshot.navigationStoreID, initialNavigationID)
            XCTAssertEqual(rootSnapshot.sheetStateID, initialSheetID)
            XCTAssertEqual(rootSnapshot.navigationPathCount, 1)
            XCTAssertTrue(recorder.navigationDestinationIdentities.contains(.tab(.pokemon)))
            XCTAssertNil(rootSnapshot.presentedSheet)
            XCTAssertFalse(rootSnapshot.isSheetPresented)
            XCTAssertEqual(listSnapshot.viewModelID, initialListID)
            XCTAssertEqual(listSnapshot.query, "Pikachu")
            XCTAssertEqual(listSnapshot.selectedTab, .caught)
            XCTAssertEqual(listSnapshot.filter.game, .shield)
            XCTAssertEqual(listSnapshot.filter.pokedex, .galar)
            XCTAssertEqual(listSnapshot.filter.sortBy, .name)
            XCTAssertEqual(listSnapshot.filter.sortOrder, .descending)
            XCTAssertTrue(listSnapshot.isFilterPresented)
            XCTAssertTrue(recorder.isPokemonFilterVisible)
            let filterPresentation = try XCTUnwrap(
                hostingController.presentedViewController,
                "The Pokémon filter sheet must remain presented after transition \(generation)."
            )
            filterPresentation.view.setNeedsLayout()
            filterPresentation.view.layoutIfNeeded()
            XCTAssertEqual(ObjectIdentifier(filterPresentation), initialFilterPresentationID)
            let currentFilterPresentationContentFrame =
                filterPresentation.view.safeAreaLayoutGuide.layoutFrame
            let filterGeometry = try XCTUnwrap(recorder.latestPokemonFilterGeometry(for: generation))
            XCTAssertGreaterThan(filterGeometry.size.width, 0)
            XCTAssertGreaterThan(filterGeometry.size.height, 0)
            XCTAssertEqual(filterGeometry.size, currentFilterPresentationContentFrame.size)
            XCTAssertEqual(filterGeometry.horizontalSizeClass, sizeClass)
            let geometry = try XCTUnwrap(recorder.latestGeometry(for: generation))
            XCTAssertEqual(geometry.size.width, size.width, accuracy: 1)
            XCTAssertGreaterThan(geometry.size.height, 0)
            XCTAssertEqual(geometry.frame.size, geometry.size)
            XCTAssertEqual(geometry.horizontalSizeClass, sizeClass)
            if generation == 1 {
                XCTAssertGreaterThan(abs(geometry.size.height - initialRootGeometry.size.height), 1)
            }
            if generation == 2 {
                XCTAssertEqual(geometry.size, initialRootGeometry.size)
            }
            attachHostedScreenshot(
                window,
                named: "Pokémon filter presented transition \(generation)",
                to: self
            )
            attachHostedLayoutEvidence(
                "host: \(size)\ndynamicType: \(hostingController.view.traitCollection.preferredContentSizeCategory.rawValue)\nroot: size=\(geometry.size), frame=\(geometry.frame), horizontalSizeClass=\(String(describing: geometry.horizontalSizeClass))\nfilter: measuredSize=\(filterGeometry.size), presentationContentFrame=\(currentFilterPresentationContentFrame), horizontalSizeClass=\(String(describing: filterGeometry.horizontalSizeClass))",
                named: "Pokémon filter transition \(generation) geometry",
                to: self
            )
        }
    }

    func testContentViewContinuityObservationDetectsForcedRootRemount() async throws {
        let isolatedDefaults = IsolatedUserDefaults()
        defer { isolatedDefaults.cleanUp() }
        let settings = AppSettings(userDefaults: isolatedDefaults.defaults)
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let persistenceStores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let recorder = AdaptiveContinuityRecorder()
        var didConfigureRoot = false

        let continuity = ContentViewContinuityProbe(
            transitionGeneration: { recorder.generation },
            onGeometry: recorder.record,
            onRootSnapshot: recorder.record,
            onRootActionsReady: { actions in
                guard !didConfigureRoot else { return }
                didConfigureRoot = true
                Task { @MainActor in
                    await Task.yield()
                    recorder.navigationStore = actions.navigationOwner
                    recorder.sheetState = actions.sheetOwner
                    actions.setNavigationPath([.tab(.pokemon)])
                }
            },
            pokemonListUserDefaults: isolatedDefaults.defaults
        )
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity).id(UUID())
        }
        let compactSize = CGSize(width: 390, height: 844)
        let hostedContent = try HostedContentView(rootView: rootView, size: compactSize)
        let hostingController = hostedContent.hostingController
        let window = hostedContent.window
        let container = hostedContent.container
        let widthConstraint = hostedContent.widthConstraint
        let heightConstraint = hostedContent.heightConstraint
        defer { hostedContent.remove() }

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(of: [initialRoot, initialGeometry], timeout: 5)
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 0)),
            in: hostingController,
            expectedSizeClass: .compact
        )

        let originalNavigationID = try XCTUnwrap(recorder.latestRootSnapshot(for: 0)).navigationStoreID
        XCTAssertNotNil(recorder.navigationStore)

        recorder.generation = 1
        let remountedRoot = recorder.expectRootSnapshot(
            generation: 1,
            sizeClass: .compact,
            pathCount: 0,
            sheet: nil
        )
        hostingController.rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity).id(UUID())
        }
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let remountedGeometry = recorder.expectGeometry(
            generation: 1,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(of: [remountedRoot, remountedGeometry], timeout: 5)
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 1)),
            in: hostingController,
            expectedSizeClass: .compact
        )

        let remountedSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 1))
        XCTAssertEqual(remountedSnapshot.navigationPathCount, 0)
        XCTAssertTrue(
            recorder.navigationStore == nil || remountedSnapshot.navigationStoreID != originalNavigationID,
            "A root remount must be detected even if ObjectIdentifier is reused after deallocation."
        )
    }

    func testCheckerRoutesAlternateFormInSuppliedCatalogAndHomeClearsItsPath() async throws {
        let stores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let reader = PokemonReferenceQueries(reader: stores.nativeCatalog)
        let rows = try await reader.matchingForms(game: .sword, primary: .water, secondary: .ground)
        let row = try XCTUnwrap(rows.first { $0.pokemonName == "Gastrodon" && $0.formName == "West Sea Form" })
        let details = try stores.pokedex.fetch(
            PokemonDetail.self, filter: PokemonDetailFilter(name: "Gastrodon", game: .sword)
        )
        let detail = try XCTUnwrap(details.first)
        let alternate = try XCTUnwrap(detail.forms.dropFirst().first)
        XCTAssertEqual(alternate.name, row.formName)
        XCTAssertEqual(alternate.formIndex, row.ordinal)
        let navigation = NavigationStore()
        navigation.path.append(Route.tab(.dualType))
        var expected = navigation.path
        let empty = try PersistenceBootstrap.makeInMemoryForTesting()
        XCTAssertFalse(DualTypeChecker.open(row, in: empty.pokedex, navigation: navigation))
        XCTAssertEqual(navigation.path, expected)
        let missingForm = PokemonReferenceQueries.TypeMatch(
            game: row.game, speciesIndex: row.speciesIndex, ordinal: row.ordinal, number: row.number,
            pokemonName: row.pokemonName, formName: "Missing Form", primary: row.primary, secondary: row.secondary
        )
        XCTAssertFalse(DualTypeChecker.open(missingForm, in: stores.pokedex, navigation: navigation))
        XCTAssertEqual(navigation.path, expected)
        XCTAssertTrue(DualTypeChecker.open(row, in: stores.pokedex, navigation: navigation))
        expected.append(Route.content(.pokemonDetailForm(alternate, pokedex: .national)))
        XCTAssertEqual(navigation.path, expected)
        HomeButton.clearNavigation(in: navigation)
        XCTAssertTrue(navigation.path.isEmpty)
    }

    func testDetailBridgeRejectsMissingAndAmbiguousDestinations() throws {
        let stores = try PersistenceBootstrap.makeInMemoryForTesting()
        let context = stores.pokedexContainer.viewContext
        let navigation = NavigationStore()
        navigation.path.append(Route.tab(.dualType))
        let original = navigation.path
        let row = PokemonReferenceQueries.TypeMatch(
            game: .sword, speciesIndex: 423, ordinal: 0, number: 423, pokemonName: "Gastrodon",
            formName: "West Sea Form", primary: .water, secondary: .ground
        )
        XCTAssertNil(try stores.pokedex.resolveDetailForm(for: row))
        XCTAssertFalse(DualTypeChecker.open(row, in: stores.pokedex, navigation: navigation))
        XCTAssertEqual(navigation.path, original)
        let pokemon = StoredPokemon(context: context)
        pokemon.z_name = row.pokemonName
        pokemon.i_gameIndex = Int16(row.game.databaseIndex)
        for _ in 0..<2 {
            let form = StoredPokemonForm(context: context)
            form.z_name = row.formName
            form.z_pokemon = pokemon
            form.i_gameIndex = pokemon.i_gameIndex
        }
        XCTAssertEqual(try context.fetch(PokemonDetailFormFilter(
            pokemonName: row.pokemonName, formName: row.formName, game: row.game
        ).makeFetchRequest()).count, 2)
        XCTAssertNil(try stores.pokedex.resolveDetailForm(for: row))
        XCTAssertFalse(DualTypeChecker.open(row, in: stores.pokedex, navigation: navigation))
        XCTAssertEqual(navigation.path, original)
        let duplicate = StoredPokemon(context: context)
        duplicate.z_name = "GASTRODON"
        duplicate.i_gameIndex = pokemon.i_gameIndex
        let request = PokemonDetailFilter(name: row.pokemonName, game: row.game).makeFetchRequest()
        request.fetchLimit = 0
        XCTAssertEqual(try context.fetch(request).count, 2)
        XCTAssertNil(try stores.pokedex.resolveDetailForm(for: row))
        XCTAssertFalse(DualTypeChecker.open(row, in: stores.pokedex, navigation: navigation))
        XCTAssertEqual(navigation.path, original)
    }

    func testDualTypeStartupTraceSeparatesUnobservedAndUnreadySelections() {
        var trace = DualTypeStartupTrace()
        trace.record(.waiterArmed)
        XCTAssertEqual(trace.disposition, .selectionNotSent)

        trace.record(.firstTypeSent)
        trace.record(.secondTypeSent)
        XCTAssertEqual(trace.disposition, .noMountedSnapshot)

        let unselected = DualTypeStartupTrace.Snapshot(
            compact: true, gameMatches: true, typesMatch: false,
            loadedGameMatches: false, canNavigate: false, rowCount: 0
        )
        trace.record(unselected)
        XCTAssertEqual(trace.disposition, .latestMountedSelectionDoesNotMatch)

        trace.record(.init(
            compact: true, gameMatches: true, typesMatch: true,
            loadedGameMatches: false, canNavigate: false, rowCount: 0
        ))
        XCTAssertEqual(trace.disposition, .selectionObservedButNotReady)

        trace.record(unselected)
        XCTAssertEqual(trace.disposition, .latestMountedSelectionDoesNotMatch)
    }

    func testDualTypeStartupTracePreservesAnEarlyReadySnapshotInBoundedEvidence() {
        let ready = DualTypeStartupTrace.Snapshot(
            compact: true, gameMatches: true, typesMatch: true,
            loadedGameMatches: true, canNavigate: true, rowCount: 12
        )
        var trace = DualTypeStartupTrace()
        trace.record(.rootActionsReady)
        trace.record(.routeSent)
        trace.record(.dualTypeActionsReady)
        trace.record(.firstTypeSent)
        trace.record(.secondTypeSent)
        trace.record(ready)
        trace.record(.waiterArmed)
        for index in 0..<20 {
            trace.record(.init(
                compact: true, gameMatches: true, typesMatch: true,
                loadedGameMatches: false, canNavigate: false, rowCount: index
            ))
        }

        XCTAssertEqual(trace.disposition, .readyOnlyBeforeWaiterArmed)
        XCTAssertEqual(trace.events.count, 16)
        XCTAssertTrue(trace.events.contains("waiterArmed"))
        XCTAssertTrue(trace.events.last?.hasSuffix("rows=19") == true)
        XCTAssertLessThan(trace.summary.utf8.count, 2_048)

        trace.record(ready)
        XCTAssertEqual(trace.disposition, .readyAfterWaiterArmed)
    }

    func testContentViewPreservesDualTypeSelectionsAcrossResizing() async throws {
        let isolatedDefaults = IsolatedUserDefaults()
        defer { isolatedDefaults.cleanUp() }
        let settings = AppSettings(userDefaults: isolatedDefaults.defaults)
        settings.currentGame = .sword
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let persistenceStores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let reader = PokemonReferenceQueries(reader: persistenceStores.nativeCatalog)
        let originalRows = try await reader.matchingForms(game: .sword, primary: .water, secondary: .ground)
        let changedRows = try await reader.matchingForms(game: .shield, primary: .water, secondary: .ground)
        XCTAssertFalse(originalRows.isEmpty)
        XCTAssertFalse(changedRows.isEmpty)
        XCTAssertNotEqual(originalRows, changedRows)
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let recorder = AdaptiveContinuityRecorder()
        var startupTrace = DualTypeStartupTrace()
        var didConfigureRoot = false
        var didConfigureDualTypes = false

        var continuity = ContentViewContinuityProbe(
            transitionGeneration: { recorder.generation },
            onGeometry: recorder.record,
            onRootSnapshot: recorder.record,
            onRootActionsReady: { actions in
                guard !didConfigureRoot else { return }
                didConfigureRoot = true
                startupTrace.record(.rootActionsReady)
                Task { @MainActor in
                    await Task.yield()
                    recorder.navigationStore = actions.navigationOwner
                    recorder.sheetState = actions.sheetOwner
                    actions.setNavigationPath([.tab(.dualType)])
                    startupTrace.record(.routeSent)
                }
            }
        )
        continuity.onDualTypeSnapshot = { snapshot in
            if snapshot.generation == 0 {
                startupTrace.record(.init(
                    compact: snapshot.horizontalSizeClass == .compact,
                    gameMatches: snapshot.game == .sword,
                    typesMatch: snapshot.firstType == .water && snapshot.secondType == .ground,
                    loadedGameMatches: snapshot.loadedGame == .sword,
                    canNavigate: snapshot.canNavigate,
                    rowCount: snapshot.rows.count
                ))
            }
            recorder.record(snapshot)
        }
        continuity.onDualTypeActionsReady = { actions in
            guard !didConfigureDualTypes else { return }
            didConfigureDualTypes = true
            startupTrace.record(.dualTypeActionsReady)
            Task { @MainActor in
                await Task.yield()
                actions.setFirstType(.water)
                startupTrace.record(.firstTypeSent)
                actions.setSecondType(.ground)
                startupTrace.record(.secondTypeSent)
            }
        }
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity)
        }
        let compactSize = CGSize(width: 390, height: 844)
        let hostedContent = try HostedContentView(rootView: rootView, size: compactSize)
        let hostingController = hostedContent.hostingController
        let window = hostedContent.window
        let container = hostedContent.container
        let widthConstraint = hostedContent.widthConstraint
        let heightConstraint = hostedContent.heightConstraint
        defer { hostedContent.remove() }

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil,
            selectedGame: .sword
        )
        let initialTypes = recorder.expectDualTypeSnapshot(
            generation: 0,
            sizeClass: .compact,
            game: .sword,
            firstType: .water,
            secondType: .ground
        )
        startupTrace.record(.waiterArmed)
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(of: [initialRoot, initialTypes, initialGeometry], timeout: 5)
        if recorder.isWaiting(forDualTypeSnapshot: initialTypes) {
            print("Dual-type transition 0 timeout: \(startupTrace.summary)")
        }
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 0)),
            in: hostingController,
            expectedSizeClass: .compact
        )

        let initialRootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 0))
        let initialTypeSnapshot = try XCTUnwrap(recorder.latestDualTypeSnapshot(for: 0))
        let initialNavigationID = initialRootSnapshot.navigationStoreID
        let initialSheetID = initialRootSnapshot.sheetStateID

        XCTAssertEqual(initialTypeSnapshot.readerID, ObjectIdentifier(persistenceStores.nativeCatalog))
        XCTAssertEqual(initialTypeSnapshot.rows, originalRows)
        XCTAssertEqual(initialTypeSnapshot.loadedGame, .sword)
        XCTAssertTrue(initialTypeSnapshot.canNavigate)
        XCTAssertFalse(initialTypeSnapshot.destinationFailed)

        // The destination must consume the new app setting on resize without replacing its store.
        settings.currentGame = .shield
        for (generation, size, sizeClass) in [
            (1, CGSize(width: 1024, height: 768), UserInterfaceSizeClass.regular),
            (2, compactSize, UserInterfaceSizeClass.compact)
        ] {
            recorder.generation = generation
            let rootChanged = recorder.expectRootSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                pathCount: 1,
                sheet: nil,
                selectedGame: .shield
            )
            let typesChanged = recorder.expectDualTypeSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                game: .shield,
                firstType: .water,
                secondType: .ground
            )
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                size: mountedContentSize(in: hostingController)
            )
            await fulfillment(of: [rootChanged, typesChanged, geometryChanged], timeout: 5)
            assertMountedContentGeometry(
                try XCTUnwrap(recorder.latestGeometry(for: generation)),
                in: hostingController,
                expectedSizeClass: sizeClass
            )

            let rootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: generation))
            let typeSnapshot = try XCTUnwrap(recorder.latestDualTypeSnapshot(for: generation))
            XCTAssertEqual(rootSnapshot.navigationStoreID, initialNavigationID)
            XCTAssertEqual(rootSnapshot.sheetStateID, initialSheetID)
            XCTAssertEqual(rootSnapshot.navigationPathCount, 1)
            XCTAssertEqual(rootSnapshot.selectedGame, .shield)
            XCTAssertFalse(rootSnapshot.isSheetPresented)
            XCTAssertNil(rootSnapshot.presentedSheet)
            XCTAssertEqual(typeSnapshot.storeID, initialTypeSnapshot.storeID)
            XCTAssertEqual(typeSnapshot.readerID, initialTypeSnapshot.readerID)
            XCTAssertEqual(typeSnapshot.readerGeneration, initialTypeSnapshot.readerGeneration)
            XCTAssertEqual(typeSnapshot.game, .shield)
            XCTAssertEqual(typeSnapshot.loadedGame, .shield)
            XCTAssertEqual(typeSnapshot.rows, changedRows)
            XCTAssertTrue(typeSnapshot.canNavigate)
            XCTAssertFalse(typeSnapshot.destinationFailed)
            XCTAssertEqual(typeSnapshot.firstType, initialTypeSnapshot.firstType)
            XCTAssertEqual(typeSnapshot.secondType, initialTypeSnapshot.secondType)
        }
    }

    func testContentViewPreservesBattleAssistantStateAcrossResizing() async throws {
        let isolatedDefaults = IsolatedUserDefaults()
        defer { isolatedDefaults.cleanUp() }
        let settings = AppSettings(userDefaults: isolatedDefaults.defaults)
        settings.currentGame = .sword
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let persistenceStores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let pikachuForm = try XCTUnwrap(
            try persistenceStores.pokedex.fetch(
                PokemonDetailForm.self,
                filter: PokemonDetailFormFilter(
                    pokemonName: "Pikachu",
                    formName: "Pikachu",
                    game: .sword
                )
            ).first,
            "The bundled catalog must contain the Pikachu Sword form used by this assistant test."
        )
        XCTAssertEqual(pikachuForm.pokemonName, "Pikachu")
        XCTAssertEqual(pikachuForm.name, "Pikachu")
        XCTAssertEqual(pikachuForm.game, .sword)

        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let recorder = AdaptiveContinuityRecorder()
        var didConfigureRoot = false
        var didConfigureAssistant = false
        let selectedLevel = 37.0

        let continuity = ContentViewContinuityProbe(
            transitionGeneration: { recorder.generation },
            onGeometry: recorder.record,
            onRootSnapshot: recorder.record,
            onRootActionsReady: { actions in
                guard !didConfigureRoot else { return }
                didConfigureRoot = true
                Task { @MainActor in
                    await Task.yield()
                    recorder.navigationStore = actions.navigationOwner
                    recorder.sheetState = actions.sheetOwner
                    actions.setNavigationPath([.tab(.battleAssistant)])
                }
            },
            onBattleAssistantSnapshot: recorder.record,
            onBattleAssistantActionsReady: { actions in
                guard !didConfigureAssistant else { return }
                didConfigureAssistant = true
                recorder.battleAssistantViewModel = actions.viewModel
                Task { @MainActor in
                    await Task.yield()
                    actions.setPokemonForm(pikachuForm)
                    actions.setLevel(selectedLevel)
                }
            },
            battleAssistantUserDefaults: isolatedDefaults.defaults
        )
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity)
        }
        let compactSize = CGSize(width: 390, height: 844)
        let hostedContent = try HostedContentView(rootView: rootView, size: compactSize)
        let hostingController = hostedContent.hostingController
        let window = hostedContent.window
        let container = hostedContent.container
        let widthConstraint = hostedContent.widthConstraint
        let heightConstraint = hostedContent.heightConstraint
        defer { hostedContent.remove() }

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil,
            selectedGame: .sword
        )
        let initialAssistant = recorder.expectBattleAssistantSnapshot(
            generation: 0,
            sizeClass: .compact,
            game: .sword,
            level: selectedLevel,
            pokemonName: "Pikachu",
            formIndex: 0
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(of: [initialRoot, initialAssistant, initialGeometry], timeout: 5)
        assertMountedContentGeometry(
            try XCTUnwrap(recorder.latestGeometry(for: 0)),
            in: hostingController,
            expectedSizeClass: .compact
        )

        let initialRootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 0))
        let initialAssistantSnapshot = try XCTUnwrap(recorder.latestBattleAssistantSnapshot(for: 0))
        let initialNavigationID = initialRootSnapshot.navigationStoreID
        let initialSheetID = initialRootSnapshot.sheetStateID

        for (generation, size, sizeClass) in [
            (1, CGSize(width: 1024, height: 768), UserInterfaceSizeClass.regular),
            (2, compactSize, UserInterfaceSizeClass.compact)
        ] {
            recorder.generation = generation
            let rootChanged = recorder.expectRootSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                pathCount: 1,
                sheet: nil,
                selectedGame: .sword
            )
            let assistantChanged = recorder.expectBattleAssistantSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                game: .sword,
                level: selectedLevel,
                pokemonName: "Pikachu",
                formIndex: 0
            )
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                size: mountedContentSize(in: hostingController)
            )
            await fulfillment(of: [rootChanged, assistantChanged, geometryChanged], timeout: 5)
            assertMountedContentGeometry(
                try XCTUnwrap(recorder.latestGeometry(for: generation)),
                in: hostingController,
                expectedSizeClass: sizeClass
            )

            let rootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: generation))
            let assistantSnapshot = try XCTUnwrap(recorder.latestBattleAssistantSnapshot(for: generation))
            XCTAssertEqual(rootSnapshot.navigationStoreID, initialNavigationID)
            XCTAssertEqual(rootSnapshot.sheetStateID, initialSheetID)
            XCTAssertEqual(rootSnapshot.navigationPathCount, 1)
            XCTAssertEqual(rootSnapshot.selectedGame, .sword)
            XCTAssertEqual(assistantSnapshot.viewModelID, initialAssistantSnapshot.viewModelID)
            XCTAssertEqual(assistantSnapshot.game, .sword)
            XCTAssertEqual(assistantSnapshot.level, selectedLevel)
            XCTAssertEqual(assistantSnapshot.pokemonName, "Pikachu")
            XCTAssertEqual(assistantSnapshot.formIndex, 0)
            XCTAssertNotNil(recorder.battleAssistantViewModel)
        }
    }

    func testBattleAssistantLevelChangesPublishProductionLearnsetResults() async throws {
        let isolatedDefaults = IsolatedUserDefaults()
        defer { isolatedDefaults.cleanUp() }
        let settings = AppSettings(userDefaults: isolatedDefaults.defaults)
        settings.currentGame = .sword
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let persistenceStores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let pikachuForm = try XCTUnwrap(
            try persistenceStores.pokedex.fetch(
                PokemonDetailForm.self,
                filter: PokemonDetailFormFilter(
                    pokemonName: "Pikachu",
                    formName: "Pikachu",
                    game: .sword
                )
            ).first
        )
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let recorder = AdaptiveContinuityRecorder()
        var didConfigureRoot = false
        var didConfigureAssistant = false
        let level100Filter = LearnsetEntryFilter.level(pokemonForm: pikachuForm, maxLevel: 100)
        let initialQuery = recorder.expectBattleAssistantLearnsetSnapshot(filter: level100Filter)
        let actionsReady = expectation(description: "Battle Assistant exposes its app-owned state actions")
        var transitionEvidence: [String] = []

        defer {
            let queryEvents = recorder.battleAssistantLearnsetSnapshots.map { snapshot in
                let shownMoves = ["Electro Ball", "Thunder"].filter(snapshot.moveNames.contains)
                let filter = String(reflecting: snapshot.appliedFilter)
                let store = String(describing: snapshot.dataStoreIdentifier)
                let error = snapshot.underlyingErrorDescription ?? "none"
                let source = snapshot.mountedViewLevel.map { "mounted-view(level:\($0))" } ?? "query-evaluation"
                return "recordedAt=\(snapshot.recordedAt), source=\(source), mountedViewLevel=\(String(describing: snapshot.mountedViewLevel)), appliedFilter=\(filter), dataStore=\(store), state=\(snapshot.state), generation=\(snapshot.generation), observer=\(snapshot.observerIdentifier), controller=\(String(describing: snapshot.controllerIdentifier)), underlyingError=\(error), applied move results=\(shownMoves)"
            }
            let attachmentText = (transitionEvidence + queryEvents).joined(separator: "\n")
            XCTContext.runActivity(named: "Battle Assistant query transition evidence") { activity in
                let attachment = XCTAttachment(string: attachmentText)
                attachment.name = "Battle Assistant query transitions"
                attachment.lifetime = .keepAlways
                activity.add(attachment)
            }
        }

        let continuity = ContentViewContinuityProbe(
            onRootSnapshot: recorder.record,
            onRootActionsReady: { actions in
                guard !didConfigureRoot else { return }
                didConfigureRoot = true
                Task { @MainActor in
                    await Task.yield()
                    recorder.navigationStore = actions.navigationOwner
                    recorder.sheetState = actions.sheetOwner
                    actions.setNavigationPath([.tab(.battleAssistant)])
                }
            },
            onBattleAssistantSnapshot: recorder.record,
            onBattleAssistantActionsReady: { actions in
                guard !didConfigureAssistant else { return }
                didConfigureAssistant = true
                recorder.battleAssistantViewModel = actions.viewModel
                recorder.battleAssistantActions = actions
                Task { @MainActor in
                    await Task.yield()
                    actions.setPokemonForm(pikachuForm)
                    actions.setLevel(100)
                    actionsReady.fulfill()
                }
            },
            onBattleAssistantLearnsetSnapshot: recorder.record,
            battleAssistantUserDefaults: isolatedDefaults.defaults
        )
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity)
        }
        let compactSize = CGSize(width: 390, height: 844)
        let hostedContent = try HostedContentView(rootView: rootView, size: compactSize)
        let _ = hostedContent.window
        defer { hostedContent.remove() }

        let rootReady = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil,
            selectedGame: .sword
        )
        let assistantReady = recorder.expectBattleAssistantSnapshot(
            generation: 0,
            sizeClass: .compact,
            game: .sword,
            level: 100,
            pokemonName: "Pikachu",
            formIndex: 0
        )
        let transitionDeadline = ProcessInfo.processInfo.systemUptime + 60
        await fulfillment(
            of: [rootReady, assistantReady, actionsReady, initialQuery],
            timeout: min(10, max(0, transitionDeadline - ProcessInfo.processInfo.systemUptime))
        )

        var previous = try XCTUnwrap(
            recorder.latestBattleAssistantLearnsetSnapshot(matching: level100Filter),
            "The mounted Battle Assistant must consume a terminal level-100 query snapshot."
        )
        XCTAssertEqual(previous.appliedFilter, level100Filter)
        guard let initialMountedLevel = previous.mountedViewLevel else {
            XCTFail("The level-100 query result was not reported from the mounted Battle Assistant view.")
            return
        }
        XCTAssertEqual(initialMountedLevel, 100)
        XCTAssertEqual(previous.dataStoreIdentifier, ObjectIdentifier(persistenceStores.pokedex))
        let initialOwnerLevel = try XCTUnwrap(recorder.battleAssistantActions?.viewModel.level)
        let initialStateSnapshot = try XCTUnwrap(recorder.latestBattleAssistantSnapshot(for: 0))
        XCTAssertEqual(initialOwnerLevel, 100)
        XCTAssertEqual(initialStateSnapshot.level, 100)
        guard previous.state == .loaded else {
            XCTFail("Level 100 query failed: \(diagnosticDescription(for: previous))")
            return
        }
        guard let initialEvaluation = recorder.latestBattleAssistantLearnsetEvaluation(
            matching: level100Filter,
            generation: previous.generation
        ) else {
            XCTFail("The mounted level-100 results arrived without a Query evaluation observation.")
            return
        }
        XCTAssertEqual(initialEvaluation.observerIdentifier, previous.observerIdentifier)
        XCTAssertEqual(initialEvaluation.state, previous.state)
        XCTAssertEqual(initialEvaluation.moveNames, previous.moveNames)
        XCTAssertNotNil(previous.controllerIdentifier)
        XCTAssertNil(previous.underlyingErrorDescription)
        XCTAssertTrue(previous.moveNames.contains("Electro Ball"))
        XCTAssertTrue(previous.moveNames.contains("Thunder"))
        let initialFilter = String(reflecting: previous.appliedFilter)
        let initialStore = String(describing: previous.dataStoreIdentifier)
        transitionEvidence.append(
            "requested actions=setPokemonForm(Pikachu, Sword) and setLevel(100), state-owner level=\(initialOwnerLevel), mounted Battle Assistant level=\(initialStateSnapshot.level), consumed view level=\(initialMountedLevel), appliedFilter=\(initialFilter), dataStore=\(initialStore), generation=\(previous.generation), observer=\(previous.observerIdentifier), controller=\(String(describing: previous.controllerIdentifier)), state=\(previous.state), underlyingError=none, move count=\(previous.moveNames.count), Electro Ball=true, Thunder=true"
        )

        let levels = [24, 43, 44, 55, 24]
        for level in levels {
            let expectedFilter = LearnsetEntryFilter.level(pokemonForm: pikachuForm, maxLevel: level)
            let stateReady = recorder.expectBattleAssistantSnapshot(
                generation: 0,
                sizeClass: .compact,
                game: .sword,
                level: Double(level),
                pokemonName: "Pikachu",
                formIndex: 0
            )
            let queryReady = recorder.expectBattleAssistantLearnsetSnapshot(
                filter: expectedFilter,
                afterGeneration: previous.generation
            )
            let actions = try XCTUnwrap(recorder.battleAssistantActions)
            let stateSnapshotStartIndex = recorder.battleAssistantSnapshots.count
            let ownerLevelBefore = actions.viewModel.level
            transitionEvidence.append(
                "requested action=setLevel(\(level)); state-owner before=\(ownerLevelBefore), previous query generation=\(previous.generation)"
            )
            actions.setLevel(Double(level))
            let ownerLevelAfter = actions.viewModel.level
            transitionEvidence.append("state-owner immediately after action=\(ownerLevelAfter)")
            guard ownerLevelAfter == Double(level) else {
                XCTFail("State owner did not accept requested level \(level); observed \(ownerLevelAfter).")
                break
            }
            let remaining = max(0, transitionDeadline - ProcessInfo.processInfo.systemUptime)
            await fulfillment(of: [stateReady], timeout: min(10, remaining))
            guard let stateSnapshot = recorder.battleAssistantSnapshots
                .dropFirst(stateSnapshotStartIndex)
                .last(where: { $0.level == Double(level) })
            else {
                XCTFail("State owner reached level \(level), but the mounted Battle Assistant did not observe the change.")
                break
            }
            XCTAssertEqual(stateSnapshot.level, Double(level))
            transitionEvidence.append(
                "mounted Battle Assistant observed owner level=\(stateSnapshot.level), viewModel=\(stateSnapshot.viewModelID), game=\(stateSnapshot.game), Pokémon=\(String(describing: stateSnapshot.pokemonName))/\(String(describing: stateSnapshot.formIndex))"
            )

            let queryRemaining = max(0, transitionDeadline - ProcessInfo.processInfo.systemUptime)
            await fulfillment(of: [queryReady], timeout: min(10, queryRemaining))
            guard let snapshot = recorder.latestBattleAssistantLearnsetSnapshot(
                matching: expectedFilter,
                afterGeneration: previous.generation
            ) else {
                let evaluation = recorder.latestBattleAssistantLearnsetEvaluation(
                    matching: expectedFilter,
                    afterGeneration: previous.generation
                )
                if let evaluation {
                    XCTFail("Query evaluation reached \(diagnosticDescription(for: evaluation)) but the mounted view did not consume level \(level) results.")
                } else {
                    XCTFail("The mounted state changed to level \(level), but no query evaluation for \(expectedFilter) was observed. Query refresh or evaluation observation failed.")
                }
                break
            }
            XCTAssertEqual(snapshot.appliedFilter, expectedFilter)
            guard let mountedViewLevel = snapshot.mountedViewLevel else {
                XCTFail("The terminal query result for level \(level) was not reported from the mounted Battle Assistant view.")
                break
            }
            XCTAssertEqual(mountedViewLevel, level)
            XCTAssertEqual(snapshot.dataStoreIdentifier, ObjectIdentifier(persistenceStores.pokedex))
            guard snapshot.state == .loaded else {
                XCTFail("Level \(level) query failed: \(diagnosticDescription(for: snapshot))")
                break
            }
            guard let evaluation = recorder.latestBattleAssistantLearnsetEvaluation(
                matching: expectedFilter,
                generation: snapshot.generation
            ) else {
                XCTFail("The mounted view consumed generation \(snapshot.generation), but the Query evaluation observer did not report it.")
                break
            }
            XCTAssertEqual(evaluation.observerIdentifier, snapshot.observerIdentifier)
            XCTAssertEqual(evaluation.state, snapshot.state)
            XCTAssertEqual(evaluation.moveNames, snapshot.moveNames)
            let hasElectroBall = snapshot.moveNames.contains("Electro Ball")
            let hasThunder = snapshot.moveNames.contains("Thunder")
            XCTAssertEqual(snapshot.observerIdentifier, previous.observerIdentifier)
            XCTAssertGreaterThan(snapshot.generation, previous.generation)
            XCTAssertNotNil(snapshot.controllerIdentifier)
            XCTAssertNil(snapshot.underlyingErrorDescription)
            XCTAssertTrue(hasElectroBall, "Electro Ball is learned by level 12 at selected level \(level).")
            XCTAssertEqual(hasThunder, level >= 44, "Thunder's Sword Pikachu threshold is level 44.")
            let appliedFilter = String(reflecting: snapshot.appliedFilter)
            let store = String(describing: snapshot.dataStoreIdentifier)
            transitionEvidence.append(
                "requested=\(level), owner level=\(ownerLevelAfter), mounted view level=\(mountedViewLevel), appliedFilter=\(appliedFilter), dataStore=\(store), generation=\(snapshot.generation), observer=\(snapshot.observerIdentifier), controller=\(String(describing: snapshot.controllerIdentifier)), state=\(snapshot.state), underlyingError=none, consumed move count=\(snapshot.moveNames.count), Electro Ball=\(hasElectroBall), Thunder=\(hasThunder)"
            )
            previous = snapshot
        }
    }

    private func diagnosticDescription(for snapshot: BattleAssistantLearnsetSnapshot) -> String {
        let filter = String(reflecting: snapshot.appliedFilter)
        let store = String(describing: snapshot.dataStoreIdentifier)
        let error = snapshot.underlyingErrorDescription ?? "none"
        return "mountedViewLevel=\(String(describing: snapshot.mountedViewLevel)), appliedFilter=\(filter), dataStore=\(store), state=\(snapshot.state), generation=\(snapshot.generation), observer=\(snapshot.observerIdentifier), controller=\(String(describing: snapshot.controllerIdentifier)), underlyingError=\(error), moveNames=\(snapshot.moveNames)"
    }

    func testDeferredTeamMemberEditPersistsAfterDependencyScopeEnds() async throws {
        let settings = AppSettings()
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let purchasedProductState = purchaseHarness.state
        let persistenceStores = try PersistenceBootstrap.makeInMemoryForTesting()
        let storage = RecordingTeamStorage()
        let teamStore = DefaultTeamStore(storage: storage, debounceInterval: 60)
        let storeClient = TestStoreClient()
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(storeClient)
        )
        let context = AppDependencyContext(
            appSettings: settings,
            purchasedProductState: purchasedProductState,
            storeClientReference: dependencyScope.storeClientReference,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        )

        let teamID = UUID()
        let memberID = UUID()
        let originalLevel = 12
        let editedLevel = 42
        let member = TeamMember(
            pokemon: "Synthetic Pokémon",
            formName: "Synthetic Form",
            nickname: "Before edit",
            level: originalLevel,
            hp: .init(baseValue: 39, ev: 0, iv: 0),
            attack: .init(baseValue: 52, ev: 0, iv: 0),
            defense: .init(baseValue: 43, ev: 0, iv: 0),
            specialAttack: .init(baseValue: 60, ev: 0, iv: 0),
            specialDefense: .init(baseValue: 50, ev: 0, iv: 0),
            speed: .init(baseValue: 65, ev: 0, iv: 0),
            move1: nil,
            move2: nil,
            move3: nil,
            move4: nil,
            nature: nil,
            ability: nil,
            heldItem: nil,
            game: .sword,
            internalID: memberID
        )
        teamStore.setTeams(
            [Team(name: "Synthetic Team", members: [member], internalID: teamID)],
            forGame: .sword
        )

        // The list reloads from the store publisher after this dependency scope has returned.
        let listViewModel = context.withValues { TeamListViewModel() }
        let publishedSection = expectation(description: "The team section is published")
        let sectionObservation = listViewModel.$sections
            .first { sections in
                sections.contains { section in
                    section.teams.contains { $0.team.internalID == teamID }
                }
            }
            .sink { _ in publishedSection.fulfill() }
        defer { sectionObservation.cancel() }
        await fulfillment(of: [publishedSection], timeout: 2)

        let teamViewModel = try XCTUnwrap(
            listViewModel.sections
                .flatMap(\.teams)
                .first { $0.team.internalID == teamID }
        )
        let memberViewModel = try XCTUnwrap(
            teamViewModel.members.first { $0.teamMember.internalID == memberID }
        )
        XCTAssertEqual(memberViewModel.level, Double(originalLevel))

        let storedEditPublished = expectation(description: "The injected team store publishes the edited member")
        let storeObservation = teamStore.teams
            .dropFirst()
            .first { teams in
                teams[.sword]?.contains { storedTeam in
                    storedTeam.internalID == teamID
                        && storedTeam.members.contains { storedMember in
                            storedMember.internalID == memberID && storedMember.level == editedLevel
                        }
                } == true
            }
            .sink { _ in storedEditPublished.fulfill() }
        defer { storeObservation.cancel() }

        memberViewModel.level = Double(editedLevel)
        await fulfillment(of: [storedEditPublished], timeout: 2)

        teamStore.flushPendingWrites()
        let reloadedStore = DefaultTeamStore(storage: storage, debounceInterval: 60)
        let reloadedTeam = try XCTUnwrap(
            reloadedStore.getTeams(forGame: .sword).first { $0.internalID == teamID }
        )
        let reloadedMember = try XCTUnwrap(
            reloadedTeam.members.first { $0.internalID == memberID }
        )

        XCTAssertEqual(reloadedTeam.internalID, teamID)
        XCTAssertEqual(reloadedMember.internalID, memberID)
        XCTAssertEqual(reloadedMember.level, editedLevel)
    }

    func testProductIdentifiersAndPurchaseMasksRemainStable() {
        let expected: [(PokepediaProduct, String, Int64)] = [
            (.all3DSGames, "com.danielbyon.pokepedia.iap.all3dsgames", 267_386_880),
            (.allDSGames, "com.danielbyon.pokepedia.iap.alldsgames", 1_046_528),
            (.allGameBoyGames, "com.danielbyon.pokepedia.iap.allgameboygames", 2_047),
            (.allSwitchGames, "com.danielbyon.pokepedia.iap.allswitchgames", 137_170_518_016),
            (.allGames, "com.danielbyon.pokepedia.iap.allgames", 137_438_953_471),
            (.generation1, "com.danielbyon.pokepedia.iap.generation1", 7),
            (.generation2, "com.danielbyon.pokepedia.iap.generation2", 56),
            (.rubySapphireEmerald, "com.danielbyon.pokepedia.iap.rubysapphireemerald", 448),
            (.fireRedLeafGreen, "com.danielbyon.pokepedia.iap.fireredleafgreen", 1_536),
            (.diamondPearlPlatinum, "com.danielbyon.pokepedia.iap.diamondpearlplatinum", 14_336),
            (.heartGoldSoulSilver, "com.danielbyon.pokepedia.iap.heartgoldsoulsilver", 49_152),
            (.blackWhite, "com.danielbyon.pokepedia.iap.blackwhite", 196_608),
            (.black2White2, "com.danielbyon.pokepedia.iap.black2white2", 786_432),
            (.xY, "com.danielbyon.pokepedia.iap.xy", 3_145_728),
            (.omegaRubyAlphaSapphire, "com.danielbyon.pokepedia.iap.omegarubyalphasapphire", 12_582_912),
            (.sunMoon, "com.danielbyon.pokepedia.iap.sunmoon", 50_331_648),
            (.ultraSunUltraMoon, "com.danielbyon.pokepedia.iap.ultrasunultramoon", 201_326_592),
            (.letsGoPikachuLetsGoEevee, "com.danielbyon.pokepedia.iap.letsgopikachuletsgoeevee", 805_306_368),
            (.swordShield, "com.danielbyon.pokepedia.iap.swordshield", 3_221_225_472),
            (.smallTip, "com.danielbyon.pokepedia.iap.tipjarsmall", 0),
            (.mediumTip, "com.danielbyon.pokepedia.iap.tipjarmedium", 0),
            (.largeTip, "com.danielbyon.pokepedia.iap.tipjarlarge", 0)
        ]

        for (product, identifier, mask) in expected {
            XCTAssertEqual(product.productIdentifier, identifier)
            XCTAssertEqual(product.bitwiseValue, mask, product.rawValue)
        }
    }

    func testPersistedPurchaseBitsKeepJSONEncodingAndMergeByOr() throws {
        let original = PokepediaProduct.generation1.bitwiseValue
        let harness = PurchasedProductStateTestHarness(persistedPurchaseState: original)
        defer { harness.cleanUp() }

        XCTAssertEqual(harness.state.purchaseState, original)
        XCTAssertTrue(harness.state.hasPurchasedProduct(.generation1))

        harness.state.processPurchasedProductIdentifier(PokepediaProduct.generation2.productIdentifier)

        let merged = original | PokepediaProduct.generation2.bitwiseValue
        XCTAssertEqual(harness.state.purchaseState, merged)
        XCTAssertEqual(harness.cloudStore.writtenValues, [merged])
        XCTAssertEqual(harness.cloudStore.writtenKeys, [harness.purchaseStateKey])
        XCTAssertEqual(harness.cloudStore.synchronizeCount, 2)

        let persistedData = try XCTUnwrap(harness.defaults.data(forKey: harness.purchaseStateKey))
        XCTAssertEqual(try JSONDecoder().decode(Int64.self, from: persistedData), merged)
    }

    func testTipPurchaseKeepsPurchaseMaskAtZero() {
        let harness = PurchasedProductStateTestHarness()
        defer { harness.cleanUp() }

        harness.state.processPurchasedProductIdentifier(PokepediaProduct.smallTip.productIdentifier)

        XCTAssertEqual(harness.state.purchaseState, 0)
        XCTAssertEqual(harness.cloudStore.writtenValues, [0])
    }

    func testExternalCloudChangeNotificationMergesFromInjectedStoreAndFiltersObject() async {
        let original = PokepediaProduct.generation1.bitwiseValue
        let remote = PokepediaProduct.generation2.bitwiseValue
        let harness = PurchasedProductStateTestHarness(
            persistedPurchaseState: original,
            remotePurchaseState: remote
        )
        defer { harness.cleanUp() }
        let firstRead = expectation(description: "The matching external-change notification reads cloud state")
        harness.cloudStore.onRead = { key in
            XCTAssertEqual(key, harness.purchaseStateKey)
            if harness.cloudStore.readKeys.count == 1 {
                firstRead.fulfill()
            }
        }

        harness.notificationCenter.post(
            name: NSUbiquitousKeyValueStore.didChangeExternallyNotification,
            object: NSObject()
        )
        harness.notificationCenter.post(
            name: NSUbiquitousKeyValueStore.didChangeExternallyNotification,
            object: harness.cloudStore.notificationObject
        )

        await fulfillment(of: [firstRead], timeout: 2)
        let mainQueueDrained = expectation(description: "All queued notification deliveries have run")
        DispatchQueue.main.async { mainQueueDrained.fulfill() }
        await fulfillment(of: [mainQueueDrained], timeout: 2)

        XCTAssertEqual(harness.cloudStore.readKeys, [harness.purchaseStateKey])
        XCTAssertEqual(harness.state.purchaseState, original | remote)
    }

    func testGameAuthorizationCalculationUsesThePersistedPurchaseMask() {
        XCTAssertFalse(PurchasedProductState.gameAccessAllowed(game: .red, purchaseState: 0))
        XCTAssertTrue(PurchasedProductState.gameAccessAllowed(
            game: .red,
            purchaseState: Game.red.bitwiseValue
        ))
        XCTAssertFalse(PurchasedProductState.gameAccessAllowed(
            game: .red,
            purchaseState: Game.blue.bitwiseValue
        ))
    }

    func testTeamStoreDependencyCarriesTheInjectedInstanceToAChildTask() async {
        let store = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let expectedIdentity = ObjectIdentifier(store as AnyObject)

        let resolvedIdentity = await withDependencies {
            $0.teamStore = store
        } operation: {
            await Task {
                @Dependency(\.teamStore) var resolvedStore
                return ObjectIdentifier(resolvedStore as AnyObject)
            }.value
        }

        XCTAssertEqual(resolvedIdentity, expectedIdentity)
    }

    func testSeparateDependencyConfigurationsUseTheirInjectedStorage() {
        let firstStorage = VolatileTeamStorage()
        firstStorage.saveTeams([Team(name: "First")], forGame: .sword)
        let secondStorage = VolatileTeamStorage()
        secondStorage.saveTeams([Team(name: "Second")], forGame: .sword)

        let firstTeams = withDependencies {
            $0.teamStorage = firstStorage
        } operation: {
            @Dependency(\.teamStorage) var storage
            return storage.loadTeams(forGame: .sword)
        }

        let secondTeams = withDependencies {
            $0.teamStorage = secondStorage
        } operation: {
            @Dependency(\.teamStorage) var storage
            return storage.loadTeams(forGame: .sword)
        }

        XCTAssertEqual(firstTeams?.map(\.name), ["First"])
        XCTAssertEqual(secondTeams?.map(\.name), ["Second"])
    }

    func testTestDependencyDefaultsToIsolatedVolatileStorage() {
        let firstTeams = withDependencies {
            $0 = .test
        } operation: {
            @Dependency(\.teamStorage) var storage
            XCTAssertTrue(storage is VolatileTeamStorage)
            storage.saveTeams([Team(name: "First context")], forGame: .sword)
            return storage.loadTeams(forGame: .sword)
        }

        let secondTeams = withDependencies {
            $0 = .test
        } operation: {
            @Dependency(\.teamStorage) var storage
            XCTAssertTrue(storage is VolatileTeamStorage)
            return storage.loadTeams(forGame: .sword)
        }

        XCTAssertEqual(firstTeams?.map(\.name), ["First context"])
        XCTAssertNil(secondTeams)
    }

    func testVolatileStorageKeepsConcurrentSnapshotsReadable() async {
        let storage = VolatileTeamStorage()
        let validNames = Set((0..<32).flatMap { worker in
            (0..<32).map { "Team \(worker)-\($0)" }
        })

        let invalidReadCount = await withTaskGroup(of: Bool.self, returning: Int.self) { group in
            for worker in 0..<32 {
                group.addTask {
                    for iteration in 0..<32 {
                        storage.saveTeams([Team(name: "Team \(worker)-\(iteration)")], forGame: .sword)
                        let snapshot = storage.loadTeams(forGame: .sword)
                        guard snapshot?.count == 1,
                              let name = snapshot?.first?.name,
                              validNames.contains(name)
                        else { return false }
                    }
                    return true
                }
            }

            var invalidReads = 0
            for await isValid in group where !isValid {
                invalidReads += 1
            }
            return invalidReads
        }

        XCTAssertEqual(invalidReadCount, 0)
    }

    func testAppStorageObservesWritesThroughTheAppGroupAccessor() async {
        let key = "pokedex.tests.app-group-observation.\(UUID().uuidString)"
        let readerDefaults = UserDefaults.appGroup
        let writerDefaults = UserDefaults.appGroup
        XCTAssertTrue(readerDefaults === writerDefaults)
        readerDefaults.removeObject(forKey: key)

        let appeared = expectation(description: "The preference view appeared")
        let changed = expectation(description: "AppStorage observed the shared defaults handle")
        let rootView = AppGroupPreferenceObservationView(
            key: key,
            onAppear: { appeared.fulfill() },
            onChange: { value in
                if value { changed.fulfill() }
            }
        )
        let windowScene = UIApplication.shared.connectedScenes
            .compactMap { $0 as? UIWindowScene }
            .first
        guard let windowScene else {
            XCTFail("The test host must have an active window scene")
            return
        }
        let window = UIWindow(windowScene: windowScene)
        window.rootViewController = UIHostingController(rootView: rootView)
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            writerDefaults.removeObject(forKey: key)
        }

        await fulfillment(of: [appeared], timeout: 2)
        writerDefaults.set(true, forKey: key)
        await fulfillment(of: [changed], timeout: 2)
    }

    func testLegacyAppSettingsRestoreSelectedGameAndDisplayUnits() throws {
        let isolated = IsolatedUserDefaults()
        defer { isolated.cleanUp() }
        let defaults = isolated.defaults
        let heightKey = "shouldUseMetersForHeight"
        let weightKey = "shouldUseKilogramsForWeight"
        let gameKey = "com.danielbyon.pokedex.currentGame"
        let form = PokemonDetailForm.charizard
        let metricHeight = LengthFormatter.height.string(fromValue: 1.7, unit: .meter)
        let imperialHeight = LengthFormatter.height.string(fromValue: 5.5774278215, unit: .foot)
        let metricWeight = MassFormatter.weight.string(fromValue: 90.5, unit: .kilogram)
        let imperialWeight = MassFormatter.weight.string(fromValue: 199.518347, unit: .pound)
        XCTAssertNotEqual(metricHeight, imperialHeight)
        XCTAssertNotEqual(metricWeight, imperialWeight)

        for (height, weight) in [(false, true), (true, false), (false, false), (true, true)] {
            let heightData = Data((height ? "true" : "false").utf8)
            let weightData = Data((weight ? "true" : "false").utf8)
            defaults.set(Data(#""scarlet""#.utf8), forKey: gameKey)
            defaults.set(heightData, forKey: heightKey)
            defaults.set(weightData, forKey: weightKey)
            XCTAssertEqual(defaults.data(forKey: heightKey), heightData)
            XCTAssertEqual(defaults.data(forKey: weightKey), weightData)
            let restored = AppSettings(userDefaults: defaults)
            XCTAssertEqual(restored.currentGame, .scarlet)
            XCTAssertEqual(restored.shouldUseMetersForHeight, height)
            XCTAssertEqual(restored.shouldUseKilogramsForWeight, weight)
            let view = PokemonBasicInfo(pokemon: .charizard, pokemonForm: form, appSettings: restored)
            XCTAssertEqual(view.heightString, height ? metricHeight : imperialHeight, "Height from historical JSON (\(height), \(weight))")
            XCTAssertEqual(view.weightString, weight ? metricWeight : imperialWeight, "Weight from historical JSON (\(height), \(weight))")
        }

        let settings = AppSettings(userDefaults: defaults)
        var preferenceChanges = 0
        let observation = settings.objectWillChange.sink { _ in
            preferenceChanges += 1
        }
        defer { observation.cancel() }
        let view = PokemonBasicInfo(pokemon: .charizard, pokemonForm: form, appSettings: settings)
        settings.shouldUseMetersForHeight = false
        XCTAssertEqual(view.heightString, imperialHeight)
        XCTAssertEqual(view.weightString, metricWeight)
        settings.shouldUseKilogramsForWeight = false
        XCTAssertEqual(view.heightString, imperialHeight)
        XCTAssertEqual(view.weightString, imperialWeight)
        XCTAssertEqual(preferenceChanges, 2)

        let indeterminateForm = PokemonDetailForm(
            name: form.name, pokemonName: form.pokemonName,
            baseExperienceYield: form.baseExperienceYield, baseFriendship: form.baseFriendship,
            color: form.color, familyName: form.familyName, formIndex: form.formIndex, game: form.game,
            heightInMeters: -1.7, index: form.index, pokedexEntry: form.pokedexEntry,
            primaryType: form.primaryType, secondaryType: form.secondaryType, species: form.species,
            weightInKilograms: -1, spriteName: "006-menusprite", baseStats: form.baseStats,
            evolutions: form.evolutions, evYield: form.evYield, hiddenAbility: form.hiddenAbility,
            primaryAbility: form.primaryAbility, secondaryAbility: form.secondaryAbility,
            pokedexNumbers: form.pokedexNumbers
        )
        let special = PokemonBasicInfo(pokemon: .charizard, pokemonForm: indeterminateForm, appSettings: settings)
        XCTAssertEqual(special.heightString, imperialHeight + "+")
        XCTAssertEqual(special.weightString, "???")
        settings.shouldUseMetersForHeight = true
        settings.shouldUseKilogramsForWeight = true
        XCTAssertEqual(special.heightString, metricHeight + "+")
        XCTAssertEqual(special.weightString, "???")
    }

    func testLegacyPurchaseMaskRestoresPaidAccess() throws {
        let isolated = IsolatedUserDefaults()
        defer { isolated.cleanUp() }
        let key = "PurchasedProductState.purchasedKey"
        let historicalMask: Int64 = 137_170_518_016
        let data = Data("137170518016".utf8)
        isolated.defaults.set(data, forKey: key)
        let cloud = InMemoryPurchaseStateCloudStore(value: 0)
        let state = PurchasedProductState(
            appGroupDefaults: isolated.defaults,
            cloudStore: cloud,
            notificationCenter: NotificationCenter()
        )

        XCTAssertEqual(state.purchaseState, historicalMask)
        XCTAssertEqual(PokepediaProduct.allSwitchGames.productIdentifier, "com.danielbyon.pokepedia.iap.allswitchgames")
        XCTAssertTrue(state.hasPurchasedProduct(.allSwitchGames))
        XCTAssertTrue(PurchasedProductState.gameAccessAllowed(game: .scarlet, purchaseState: state.purchaseState))
        XCTAssertFalse(PurchasedProductState.gameAccessAllowed(game: .red, purchaseState: state.purchaseState))
        XCTAssertEqual(isolated.defaults.data(forKey: key), data)
        XCTAssertTrue(cloud.writtenKeys.isEmpty)
    }

    func testExplicitFlushPersistsLatestSnapshotSynchronously() {
        let member = makeTeamMember(form: .charizard, id: UUID(), nickname: "Before", level: 12)
        let seed = Team(name: "Saved", members: [member])
        let other = Team(name: "Other game")
        let storage = RecordingTeamStorage(teamsByGame: [.sword: [seed], .shield: [other]])
        let center = NotificationCenter()
        let store = DefaultTeamStore(storage: storage, notificationCenter: center, debounceInterval: 3_600)
        let notifications = TeamWriteNotifications()
        let observer = center.addObserver(forName: .teamsUpdated, object: nil, queue: nil) { _ in
            notifications.record(writeCount: storage.saveCount)
        }
        defer { center.removeObserver(observer) }
        var published: [[Game: [Team]]] = []
        let observation = store.teams.dropFirst().sink { published.append($0) }
        defer { observation.cancel() }

        var earlier = seed
        earlier.members[0].nickname = "Replaced"
        var latest = earlier
        latest.members[0].nickname = "Latest"
        for (index, submitted) in [earlier, latest].enumerated() {
            store.setTeams([submitted], forGame: .sword)
            XCTAssertEqual(published.count, index + 1)
            XCTAssertEqual(published.last, [.sword: [submitted], .shield: [other]])
            XCTAssertEqual(storage.savedTeams(for: .sword), [seed])
            XCTAssertEqual(storage.savedTeams(for: .shield), [other])
            XCTAssertEqual(storage.saveCount, 0)
            XCTAssertEqual(notifications.writeCounts, [])
        }

        store.flushPendingWrites()
        XCTAssertEqual(storage.savedTeams(for: .sword), [latest])
        XCTAssertEqual(storage.savedTeams(for: .shield), [other])
        XCTAssertEqual(storage.writesByGame, [.sword: 1, .shield: 1])
        XCTAssertEqual(notifications.writeCounts, [2])

        store.flushPendingWrites()
        XCTAssertEqual(storage.writesByGame, [.sword: 1, .shield: 1])
        XCTAssertEqual(notifications.writeCounts, [2])
        XCTAssertEqual(published.count, 2)
    }

    func testSubmittedSnapshotIsIndependentOfLaterCallerMutation() {
        let storage = RecordingTeamStorage()
        let store = DefaultTeamStore(storage: storage, debounceInterval: 60)
        var teams = [Team(name: "Submitted")]
        store.setTeams(teams, forGame: .sword)
        teams[0].name = "Mutated after submission"

        store.flushPendingWrites()

        XCTAssertEqual(storage.savedTeams(for: .sword)?.map(\.name), ["Submitted"])
        XCTAssertEqual(storage.saveCount, 1)
    }

    func testTeardownIntentionallyDiscardsUnflushedSnapshot() {
        let storage = RecordingTeamStorage()
        var store: DefaultTeamStore? = DefaultTeamStore(storage: storage, debounceInterval: 3_600)
        store?.setTeams([Team(name: "Pending")], forGame: .sword)

        store = nil

        XCTAssertEqual(storage.saveCount, 0)
    }

    func testAccessibilityHomeGridMinimumFitsCompactViewportAfterPadding() async throws {
        let isolatedDefaults = IsolatedUserDefaults()
        defer { isolatedDefaults.cleanUp() }
        let settings = AppSettings(userDefaults: isolatedDefaults.defaults)
        settings.currentGame = .sword
        let purchaseHarness = PurchasedProductStateTestHarness()
        defer { purchaseHarness.cleanUp() }
        let persistenceStores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let recorder = AdaptiveContinuityRecorder()
        var accessibilityGridSnapshot: ContentViewGridGeometrySnapshot?
        var didObserveAccessibilityGrid = false
        let accessibilityGrid = expectation(description: "Home grid rendered at an accessibility text size")
        let continuity = ContentViewContinuityProbe(
            onGeometry: recorder.record,
            onHomeGridGeometry: { snapshot in
                guard snapshot.dynamicTypeSize.isAccessibilitySize,
                      snapshot.size.width > 0,
                      snapshot.size.height > 0,
                      !didObserveAccessibilityGrid
                else {
                    return
                }
                didObserveAccessibilityGrid = true
                accessibilityGridSnapshot = snapshot
                accessibilityGrid.fulfill()
            }
        )
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity)
        }
        let compactSize = CGSize(width: 320, height: 844)
        let hostedContent = try HostedContentView(rootView: rootView, size: compactSize)
        let hostingController = hostedContent.hostingController
        defer { hostedContent.remove() }
        hostingController.traitOverrides.preferredContentSizeCategory = .accessibilityExtraExtraExtraLarge

        resize(
            hostingController,
            container: hostedContent.container,
            widthConstraint: hostedContent.widthConstraint,
            heightConstraint: hostedContent.heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        let geometryChanged = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            size: mountedContentSize(in: hostingController)
        )
        await fulfillment(of: [geometryChanged, accessibilityGrid], timeout: 5)
        let geometry = try XCTUnwrap(recorder.latestGeometry(for: 0))
        let gridGeometry = try XCTUnwrap(accessibilityGridSnapshot)
        assertMountedContentGeometry(geometry, in: hostingController, expectedSizeClass: .compact)

        let hostView = hostingController.view!
        let safeAreaFrame = hostView.safeAreaLayoutGuide.layoutFrame
        attachHostedScreenshot(hostView, named: "Home at accessibility XXXL and 320pt", to: self)
        XCTAssertEqual(hostingController.view.traitCollection.preferredContentSizeCategory, .accessibilityExtraExtraExtraLarge)
        XCTAssertEqual(geometry.size.width, compactSize.width, accuracy: 1)
        XCTAssertEqual(geometry.horizontalSizeClass, .compact)
        XCTAssertEqual(ContentView.accessibilityHomeGridMinimumWidth, compactSize.width - 32, accuracy: 1)
        XCTAssertTrue(gridGeometry.dynamicTypeSize.isAccessibilitySize)
        XCTAssertEqual(gridGeometry.horizontalSizeClass, .compact)
        XCTAssertEqual(gridGeometry.size.width, ContentView.accessibilityHomeGridMinimumWidth, accuracy: 1)
        XCTAssertEqual(geometry.size.width - gridGeometry.size.width, 32, accuracy: 1)
        XCTAssertEqual(safeAreaFrame.width, geometry.size.width, accuracy: 1)
        attachHostedLayoutEvidence(
            "host: \(compactSize)\ndynamicType: \(hostingController.view.traitCollection.preferredContentSizeCategory.rawValue)\nroot: size=\(geometry.size), safeArea=\(safeAreaFrame), horizontalSizeClass=\(String(describing: geometry.horizontalSizeClass))\nhome grid: size=\(gridGeometry.size), dynamicTypeSize=\(gridGeometry.dynamicTypeSize)",
            named: "Accessibility home grid at 320 points",
            to: self
        )
    }

    func testImmutableNumberFormatsPreserveDisplayOutput() {
        XCTAssertEqual(PokedexNumberFormat.twoDigit.format(1), "01")
        XCTAssertEqual(PokedexNumberFormat.pokemonIndex.format(25), "025")
        XCTAssertEqual(PokedexNumberFormat.oneDecimal.format(87.5), "87.5")
        XCTAssertEqual(PokedexNumberFormat.wholeNumber.format(2), "2")
    }
}

final class TestStoreClient: StoreClientProtocol {

    @MainActor
    init() {}

    @MainActor private(set) var productRequestCount = 0
    @MainActor var productRequestObserver: (() -> Void)?

    @MainActor
    func requestProducts() async throws -> [SKProduct] {
        productRequestCount += 1
        let observer = productRequestObserver
        productRequestObserver = nil
        observer?()
        return []
    }

    func purchaseProduct(_ product: SKProduct) { }

    func restorePurchases() { }
}

private enum HostedDependencyScreen: CaseIterable {
    case chooseGame
    case settings
    case store
    case teams
}

@MainActor
private struct DeferredDependencyPresentation: View {

    @Environment(\.appDependencyContext) private var appDependencyContext
    @State private var isPresented = true

    let screen: HostedDependencyScreen

    var body: some View {
        Color.clear
            .sheet(isPresented: $isPresented) {
                let dependencies = requiredDependencies
                switch screen {
                case .chooseGame:
                    NavigationStack {
                        dependencies.withValues { GameSelector() }
                    }
                case .settings:
                    NavigationStack {
                        dependencies.withValues { Settings() }
                    }
                case .store:
                    NavigationStack {
                        Store(dependencyContext: dependencies)
                    }
                case .teams:
                    NavigationStack {
                        dependencies.withValues {
                            TeamList(game: .sword, dependencyContext: dependencies)
                        }
                    }
                }
            }
    }

    private var requiredDependencies: AppDependencyContext {
        guard let appDependencyContext else {
            preconditionFailure("Hosted presentation requires app dependency context.")
        }
        return appDependencyContext
    }
}

@MainActor
private extension DependencyAndTeamStoreTests {

    func assertHostedScreen(
        _ screen: HostedDependencyScreen,
        dependencyScope: AppDependencyScope,
        settings: AppSettings,
        purchasedProductState: PurchasedProductState,
        teamStore: DefaultTeamStore,
        persistenceStores: PersistenceStores,
        productRequest: XCTestExpectation
    ) async throws {
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchasedProductState,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            DeferredDependencyPresentation(screen: screen)
        }
        let hostingController = UIHostingController(rootView: rootView)
        let window = UIWindow(frame: UIScreen.main.bounds)
        window.rootViewController = hostingController
        window.makeKeyAndVisible()
        defer {
            window.isHidden = true
            window.rootViewController = nil
        }

        hostingController.loadViewIfNeeded()
        let clock = ContinuousClock()
        let presentationDeadline = clock.now.advanced(by: .seconds(2))
        while hostingController.presentedViewController == nil, clock.now < presentationDeadline {
            try await Task.sleep(for: .milliseconds(10))
        }

        XCTAssertNotNil(hostingController.presentedViewController, "Failed to present \(screen).")
        if case .store = screen {
            await fulfillment(of: [productRequest], timeout: 3)
        }
    }
}

@MainActor
final class PurchasedProductStateTestHarness {

    let purchaseStateKey = "PurchasedProductState.purchasedKey"
    let suiteName: String
    let defaults: UserDefaults
    let notificationCenter: NotificationCenter
    let cloudStore: InMemoryPurchaseStateCloudStore
    let state: PurchasedProductState

    init(persistedPurchaseState: Int64 = 0, remotePurchaseState: Int64 = 0) {
        suiteName = "com.danielbyon.pokepedia.tests.purchase-state.\(UUID().uuidString)"
        guard let defaults = UserDefaults(suiteName: suiteName) else {
            fatalError("Unable to create isolated purchase-state defaults")
        }
        defaults.removePersistentDomain(forName: suiteName)
        if persistedPurchaseState != 0 {
            do {
                defaults.set(try JSONEncoder().encode(persistedPurchaseState), forKey: purchaseStateKey)
            } catch {
                fatalError("Unable to encode isolated purchase-state defaults: \(error)")
            }
        }

        self.defaults = defaults
        notificationCenter = NotificationCenter()
        cloudStore = InMemoryPurchaseStateCloudStore(value: remotePurchaseState)
        state = PurchasedProductState(
            appGroupDefaults: defaults,
            cloudStore: cloudStore,
            notificationCenter: notificationCenter
        )
    }

    func cleanUp() {
        defaults.removePersistentDomain(forName: suiteName)
    }
}

/// Transition-zero XCTest evidence only; this sees mounted publications, not live query state.
private struct DualTypeStartupTrace {
    enum Stage: String {
        case rootActionsReady, routeSent, dualTypeActionsReady, firstTypeSent, secondTypeSent, waiterArmed
    }

    enum Disposition: String {
        case readyAfterWaiterArmed, readyOnlyBeforeWaiterArmed, selectionNotSent
        case noMountedSnapshot, latestMountedSelectionDoesNotMatch, selectionObservedButNotReady
    }

    struct Snapshot: Equatable {
        let compact: Bool
        let gameMatches: Bool
        let typesMatch: Bool
        let loadedGameMatches: Bool
        let canNavigate: Bool
        let rowCount: Int

        var ready: Bool {
            compact && gameMatches && typesMatch && loadedGameMatches && canNavigate && rowCount > 0
        }
    }

    private(set) var events: [String] = []
    private var latestSnapshot: Snapshot?
    private var readyBeforeArm = false
    private var readyAfterArm = false

    mutating func record(_ stage: Stage) {
        guard !events.contains(stage.rawValue) else { return }
        append(stage.rawValue)
    }

    mutating func record(_ snapshot: Snapshot) {
        if snapshot.ready {
            if events.contains(Stage.waiterArmed.rawValue) {
                readyAfterArm = true
            } else {
                readyBeforeArm = true
            }
        }
        guard snapshot != latestSnapshot else { return }
        latestSnapshot = snapshot
        append("snapshot compact=\(snapshot.compact) game=\(snapshot.gameMatches) types=\(snapshot.typesMatch) "
            + "loaded=\(snapshot.loadedGameMatches) navigate=\(snapshot.canNavigate) rows=\(snapshot.rowCount)")
    }

    var disposition: Disposition {
        if readyAfterArm { return .readyAfterWaiterArmed }
        if readyBeforeArm { return .readyOnlyBeforeWaiterArmed }
        guard events.contains(Stage.secondTypeSent.rawValue) else { return .selectionNotSent }
        guard let latestSnapshot else { return .noMountedSnapshot }
        guard latestSnapshot.gameMatches && latestSnapshot.typesMatch else {
            return .latestMountedSelectionDoesNotMatch
        }
        return .selectionObservedButNotReady
    }

    var summary: String {
        ([disposition.rawValue] + events).joined(separator: " | ")
    }

    private mutating func append(_ event: String) {
        // Keep the fixed milestones and the most recent snapshots; never dump rows or identities.
        if events.count == 16, let oldestSnapshot = events.firstIndex(where: { $0.hasPrefix("snapshot ") }) {
            events.remove(at: oldestSnapshot)
        }
        events.append(event)
    }
}

@MainActor
private final class AdaptiveContinuityRecorder {

    private struct RouteIdentityWaiter {
        let generation: Int
        let identity: ContentViewRouteIdentity
        let expectation: XCTestExpectation
    }

    private struct RootWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let pathCount: Int
        let sheet: ContentViewSheet?
        let selectedGame: Game?
        let expectation: XCTestExpectation
    }

    private struct BattleAssistantLearnsetWaiter {
        let filter: LearnsetEntryFilter
        let afterGeneration: Int?
        let expectation: XCTestExpectation
    }

    private struct PokemonListWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let query: String?
        let selectedTab: PokemonListContinuityTab?
        let filterGame: Game?
        let filterPokedex: Pokedex?
        let sortBy: PokemonFilter.SortBy?
        let sortOrder: PokedexCore.SortOrder?
        let isFilterPresented: Bool?
        let expectation: XCTestExpectation
    }

    private struct GeometryWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let size: CGSize
        let expectation: XCTestExpectation
    }

    private struct PokemonFilterGeometryWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let expectation: XCTestExpectation
    }

    private struct TeamListWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let game: Game
        let teamID: UUID
        let expectation: XCTestExpectation
    }

    private struct TeamViewWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let game: Game
        let teamID: UUID
        let memberID: UUID
        let expectation: XCTestExpectation
    }

    private struct TeamMemberEditorWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let memberID: UUID
        let game: Game
        let nickname: String
        let level: Double
        let expectation: XCTestExpectation
    }

    private struct TeamListCellGeometryWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let teamID: UUID
        let expectation: XCTestExpectation
    }

    private struct TeamViewCellGeometryWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let memberID: UUID
        let expectation: XCTestExpectation
    }

    private struct TeamMemberWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let memberID: UUID
        let game: Game
        let nickname: String
        let level: Double
        let isEditorPresented: Bool
        let expectation: XCTestExpectation
    }

    private struct DualTypeWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let game: Game
        let firstType: PokemonType
        let secondType: PokemonType
        let expectation: XCTestExpectation
    }

    private struct BattleAssistantWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let game: Game
        let level: Double
        let pokemonName: String
        let formIndex: Int
        let expectation: XCTestExpectation
    }

    private var routeIdentityWaiters: [RouteIdentityWaiter] = []
    private var rootWaiters: [RootWaiter] = []
    private var pokemonListWaiters: [PokemonListWaiter] = []
    private var geometryWaiters: [GeometryWaiter] = []
    private var pokemonFilterGeometryWaiters: [PokemonFilterGeometryWaiter] = []
    private var sheetVisibilityWaiters: [(Bool, XCTestExpectation)] = []
    private var pokemonFilterVisibilityWaiters: [(Bool, XCTestExpectation)] = []
    private var teamListWaiters: [TeamListWaiter] = []
    private var teamViewWaiters: [TeamViewWaiter] = []
    private var teamMemberEditorWaiters: [TeamMemberEditorWaiter] = []
    private var teamListCellGeometryWaiters: [TeamListCellGeometryWaiter] = []
    private var teamViewCellGeometryWaiters: [TeamViewCellGeometryWaiter] = []
    private var teamMemberWaiters: [TeamMemberWaiter] = []
    private var teamMemberEditorVisibilityWaiters: [(Bool, XCTestExpectation)] = []
    private var dualTypeWaiters: [DualTypeWaiter] = []
    private var battleAssistantWaiters: [BattleAssistantWaiter] = []

    var generation = 0
    weak var navigationStore: AnyObject?
    weak var sheetState: AnyObject?
    weak var pokemonListViewModel: AnyObject?
    weak var teamListViewModel: AnyObject?
    weak var teamViewModel: AnyObject?
    weak var teamMemberViewModel: AnyObject?
    weak var teamMemberEditorViewModel: AnyObject?
    weak var battleAssistantViewModel: AnyObject?
    var battleAssistantActions: BattleAssistantContinuityActions?
    private(set) var rootSnapshots: [ContentViewRootSnapshot] = []
    private(set) var navigationDestinationIdentities: Set<ContentViewRouteIdentity> = []
    private(set) var routeIdentitiesByGeneration: [Int: Set<ContentViewRouteIdentity>] = [:]
    private(set) var pokemonListSnapshots: [PokemonListContinuitySnapshot] = []
    private(set) var geometrySnapshots: [ContentViewGeometrySnapshot] = []
    private(set) var pokemonFilterGeometrySnapshots: [PokemonFilterGeometrySnapshot] = []
    private(set) var teamListSnapshots: [TeamListContinuitySnapshot] = []
    private(set) var teamViewSnapshots: [TeamViewContinuitySnapshot] = []
    private(set) var teamMemberEditorSnapshots: [TeamMemberEditorContinuitySnapshot] = []
    private(set) var teamListCellGeometrySnapshots: [TeamListCellGeometrySnapshot] = []
    private(set) var teamViewCellGeometrySnapshots: [TeamViewCellGeometrySnapshot] = []
    private(set) var teamMemberSnapshots: [TeamMemberContinuitySnapshot] = []
    private(set) var dualTypeSnapshots: [DualTypeContinuitySnapshot] = []
    private(set) var battleAssistantSnapshots: [BattleAssistantContinuitySnapshot] = []
    private(set) var battleAssistantLearnsetSnapshots: [BattleAssistantLearnsetSnapshot] = []
    private var battleAssistantLearnsetWaiters: [BattleAssistantLearnsetWaiter] = []
    private(set) var isRootSheetVisible = false
    private(set) var isPokemonFilterVisible = false
    private(set) var isTeamMemberEditorVisible = false

    func recordRouteIdentity(_ identity: ContentViewRouteIdentity) {
        navigationDestinationIdentities.insert(identity)
        routeIdentitiesByGeneration[generation, default: []].insert(identity)
        let fulfilled = routeIdentityWaiters.filter {
            $0.generation == generation && $0.identity == identity
        }
        routeIdentityWaiters.removeAll { waiter in
            fulfilled.contains { $0.expectation === waiter.expectation }
        }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func expectRouteIdentity(
        generation: Int,
        identity: ContentViewRouteIdentity
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Navigation destination identity at transition \(generation)")
        if routeIdentitiesByGeneration[generation]?.contains(identity) == true {
            result.fulfill()
        } else {
            routeIdentityWaiters.append(.init(
                generation: generation,
                identity: identity,
                expectation: result
            ))
        }
        return result
    }

    func record(_ snapshot: ContentViewRootSnapshot) {
        rootSnapshots.append(snapshot)
        let fulfilled = rootWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.pathCount == snapshot.navigationPathCount
            && $0.sheet == snapshot.presentedSheet
            && ($0.selectedGame == nil || $0.selectedGame == snapshot.selectedGame)
        }
        rootWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: PokemonListContinuitySnapshot) {
        pokemonListSnapshots.append(snapshot)
        let fulfilled = pokemonListWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && ($0.query == nil || $0.query == snapshot.query)
            && ($0.selectedTab == nil || $0.selectedTab == snapshot.selectedTab)
            && ($0.filterGame == nil || $0.filterGame == snapshot.filter.game)
            && ($0.filterPokedex == nil || $0.filterPokedex == snapshot.filter.pokedex)
            && ($0.sortBy == nil || $0.sortBy == snapshot.filter.sortBy)
            && ($0.sortOrder == nil || $0.sortOrder == snapshot.filter.sortOrder)
            && ($0.isFilterPresented == nil || $0.isFilterPresented == snapshot.isFilterPresented)
        }
        pokemonListWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: ContentViewGeometrySnapshot) {
        geometrySnapshots.append(snapshot)
        let fulfilled = geometryWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && abs($0.size.width - snapshot.size.width) < 2
            && abs($0.size.height - snapshot.size.height) < 2
        }
        geometryWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: PokemonFilterGeometrySnapshot) {
        pokemonFilterGeometrySnapshots.append(snapshot)
        let fulfilled = pokemonFilterGeometryWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
        }
        pokemonFilterGeometryWaiters.removeAll { waiter in
            fulfilled.contains { $0.expectation === waiter.expectation }
        }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: TeamListContinuitySnapshot) {
        teamListSnapshots.append(snapshot)
        let fulfilled = teamListWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.game == snapshot.game
            && snapshot.teamIDs.contains($0.teamID)
        }
        teamListWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: TeamViewContinuitySnapshot) {
        teamViewSnapshots.append(snapshot)
        let fulfilled = teamViewWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.game == snapshot.game
            && $0.teamID == snapshot.teamID
            && snapshot.memberIDs.contains($0.memberID)
        }
        teamViewWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: TeamMemberEditorContinuitySnapshot) {
        teamMemberEditorSnapshots.append(snapshot)
        let fulfilled = teamMemberEditorWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.memberID == snapshot.memberID
            && $0.game == snapshot.game
            && $0.nickname == snapshot.nickname
            && $0.level == snapshot.level
        }
        teamMemberEditorWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: TeamListCellGeometrySnapshot) {
        teamListCellGeometrySnapshots.append(snapshot)
        let fulfilled = teamListCellGeometryWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.teamID == snapshot.teamID
            && snapshot.size.width > 0
            && snapshot.size.height > 0
        }
        teamListCellGeometryWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: TeamViewCellGeometrySnapshot) {
        teamViewCellGeometrySnapshots.append(snapshot)
        let fulfilled = teamViewCellGeometryWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.memberID == snapshot.memberID
            && snapshot.size.width > 0
            && snapshot.size.height > 0
        }
        teamViewCellGeometryWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: TeamMemberContinuitySnapshot) {
        teamMemberSnapshots.append(snapshot)
        let fulfilled = teamMemberWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.memberID == snapshot.memberID
            && $0.game == snapshot.game
            && $0.nickname == snapshot.nickname
            && $0.level == snapshot.level
            && $0.isEditorPresented == snapshot.isEditorPresented
        }
        teamMemberWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: DualTypeContinuitySnapshot) {
        dualTypeSnapshots.append(snapshot)
        let fulfilled = dualTypeWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.game == snapshot.game
            && snapshot.loadedGame == snapshot.game
            && snapshot.canNavigate
            && !snapshot.rows.isEmpty
            && $0.firstType == snapshot.firstType
            && $0.secondType == snapshot.secondType
        }
        dualTypeWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: BattleAssistantContinuitySnapshot) {
        battleAssistantSnapshots.append(snapshot)
        guard let pokemonName = snapshot.pokemonName else { return }
        let fulfilled = battleAssistantWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && $0.game == snapshot.game
            && $0.level == snapshot.level
            && $0.pokemonName == pokemonName
            && $0.formIndex == snapshot.formIndex
        }
        battleAssistantWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: BattleAssistantLearnsetSnapshot) {
        battleAssistantLearnsetSnapshots.append(snapshot)
        let fulfilled = battleAssistantLearnsetWaiters.filter {
            snapshot.mountedViewLevel != nil
            && snapshot.state != .loading
            && snapshot.appliedFilter == $0.filter
            && ($0.afterGeneration.map { snapshot.generation > $0 } ?? true)
        }
        battleAssistantLearnsetWaiters.removeAll { waiter in
            fulfilled.contains { $0.expectation === waiter.expectation }
        }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func expectBattleAssistantLearnsetSnapshot(
        filter: LearnsetEntryFilter,
        afterGeneration: Int? = nil
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Battle Assistant query publishes a terminal requested filter")
        if battleAssistantLearnsetSnapshots.contains(where: { snapshot in
            snapshot.mountedViewLevel != nil
            && snapshot.state != .loading
            && snapshot.appliedFilter == filter
            && (afterGeneration.map { snapshot.generation > $0 } ?? true)
        }) {
            result.fulfill()
        } else {
            battleAssistantLearnsetWaiters.append(
                .init(filter: filter, afterGeneration: afterGeneration, expectation: result)
            )
        }
        return result
    }

    func latestBattleAssistantLearnsetSnapshot(
        matching filter: LearnsetEntryFilter,
        afterGeneration: Int? = nil
    ) -> BattleAssistantLearnsetSnapshot? {
        battleAssistantLearnsetSnapshots.last { snapshot in
            snapshot.mountedViewLevel != nil
            && snapshot.state != .loading
            && snapshot.appliedFilter == filter
            && (afterGeneration.map { snapshot.generation > $0 } ?? true)
        }
    }

    func latestBattleAssistantLearnsetEvaluation(
        matching filter: LearnsetEntryFilter,
        generation: Int? = nil,
        afterGeneration: Int? = nil
    ) -> BattleAssistantLearnsetSnapshot? {
        battleAssistantLearnsetSnapshots.last { snapshot in
            snapshot.mountedViewLevel == nil
            && snapshot.appliedFilter == filter
            && (generation == nil || snapshot.generation == generation)
            && (afterGeneration.map { snapshot.generation > $0 } ?? true)
        }
    }

    func recordSheetVisibility(_ isVisible: Bool) {
        isRootSheetVisible = isVisible
        let fulfilled = sheetVisibilityWaiters.filter { $0.0 == isVisible }
        sheetVisibilityWaiters.removeAll { waiter in fulfilled.contains { $0.1 === waiter.1 } }
        fulfilled.forEach { $0.1.fulfill() }
    }

    func recordPokemonFilterVisibility(_ isVisible: Bool) {
        isPokemonFilterVisible = isVisible
        let fulfilled = pokemonFilterVisibilityWaiters.filter { $0.0 == isVisible }
        pokemonFilterVisibilityWaiters.removeAll { waiter in fulfilled.contains { $0.1 === waiter.1 } }
        fulfilled.forEach { $0.1.fulfill() }
    }

    func recordTeamMemberEditorVisibility(_ isVisible: Bool) {
        isTeamMemberEditorVisible = isVisible
        let fulfilled = teamMemberEditorVisibilityWaiters.filter { $0.0 == isVisible }
        teamMemberEditorVisibilityWaiters.removeAll { waiter in fulfilled.contains { $0.1 === waiter.1 } }
        fulfilled.forEach { $0.1.fulfill() }
    }

    func expectRootSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        pathCount: Int,
        sheet: ContentViewSheet?,
        selectedGame: Game? = nil
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "ContentView state at transition \(generation)")
        let isSatisfied = rootSnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && $0.navigationPathCount == pathCount
            && $0.presentedSheet == sheet
            && (selectedGame == nil || selectedGame == $0.selectedGame)
        }
        if isSatisfied {
            result.fulfill()
        } else {
            rootWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                pathCount: pathCount,
                sheet: sheet,
                selectedGame: selectedGame,
                expectation: result
            ))
        }
        return result
    }

    func expectPokemonListSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        query: String? = nil,
        selectedTab: PokemonListContinuityTab? = nil,
        filterGame: Game? = nil,
        filterPokedex: Pokedex? = nil,
        sortBy: PokemonFilter.SortBy? = nil,
        sortOrder: PokedexCore.SortOrder? = nil,
        isFilterPresented: Bool? = nil
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Pokémon list state at transition \(generation)")
        let isSatisfied = pokemonListSnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && (query == nil || query == $0.query)
            && (selectedTab == nil || selectedTab == $0.selectedTab)
            && (filterGame == nil || filterGame == $0.filter.game)
            && (filterPokedex == nil || filterPokedex == $0.filter.pokedex)
            && (sortBy == nil || sortBy == $0.filter.sortBy)
            && (sortOrder == nil || sortOrder == $0.filter.sortOrder)
            && (isFilterPresented == nil || isFilterPresented == $0.isFilterPresented)
        }
        if isSatisfied {
            result.fulfill()
        } else {
            pokemonListWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                query: query,
                selectedTab: selectedTab,
                filterGame: filterGame,
                filterPokedex: filterPokedex,
                sortBy: sortBy,
                sortOrder: sortOrder,
                isFilterPresented: isFilterPresented,
                expectation: result
            ))
        }
        return result
    }

    func expectGeometry(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        size: CGSize
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "ContentView geometry at transition \(generation)")
        let isSatisfied = geometrySnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && abs($0.size.width - size.width) < 2
            && abs($0.size.height - size.height) < 2
        }
        if isSatisfied {
            result.fulfill()
        } else {
            geometryWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                size: size,
                expectation: result
            ))
        }
        return result
    }

    func expectPokemonFilterGeometry(
        generation: Int,
        sizeClass: UserInterfaceSizeClass
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Mounted Pokémon filter geometry at transition \(generation)")
        let isSatisfied = pokemonFilterGeometrySnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
        }
        if isSatisfied {
            result.fulfill()
        } else {
            pokemonFilterGeometryWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                expectation: result
            ))
        }
        return result
    }

    func expectTeamListSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        game: Game,
        teamID: UUID
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Team list destination at transition \(generation)")
        let isSatisfied = teamListSnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && $0.game == game
            && $0.teamIDs.contains(teamID)
        }
        if isSatisfied {
            result.fulfill()
        } else {
            teamListWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                game: game,
                teamID: teamID,
                expectation: result
            ))
        }
        return result
    }

    func expectTeamViewSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        game: Game,
        teamID: UUID,
        memberID: UUID
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Team destination at transition \(generation)")
        let isSatisfied = teamViewSnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && $0.game == game
            && $0.teamID == teamID
            && $0.memberIDs.contains(memberID)
        }
        if isSatisfied {
            result.fulfill()
        } else {
            teamViewWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                game: game,
                teamID: teamID,
                memberID: memberID,
                expectation: result
            ))
        }
        return result
    }

    func expectTeamMemberEditorSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        memberID: UUID,
        game: Game,
        nickname: String,
        level: Double
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Mounted team editor values at transition \(generation)")
        let isSatisfied = teamMemberEditorSnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && $0.memberID == memberID
            && $0.game == game
            && $0.nickname == nickname
            && $0.level == level
        }
        if isSatisfied {
            result.fulfill()
        } else {
            teamMemberEditorWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                memberID: memberID,
                game: game,
                nickname: nickname,
                level: level,
                expectation: result
            ))
        }
        return result
    }

    func expectTeamListCellGeometry(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        teamID: UUID
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Rendered team link geometry at transition \(generation)")
        let isSatisfied = teamListCellGeometrySnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && $0.teamID == teamID
            && $0.size.width > 0
            && $0.size.height > 0
        }
        if isSatisfied {
            result.fulfill()
        } else {
            teamListCellGeometryWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                teamID: teamID,
                expectation: result
            ))
        }
        return result
    }

    func expectTeamViewCellGeometry(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        memberID: UUID
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Rendered member link geometry at transition \(generation)")
        let isSatisfied = teamViewCellGeometrySnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && $0.memberID == memberID
            && $0.size.width > 0
            && $0.size.height > 0
        }
        if isSatisfied {
            result.fulfill()
        } else {
            teamViewCellGeometryWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                memberID: memberID,
                expectation: result
            ))
        }
        return result
    }

    func expectTeamMemberSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        memberID: UUID,
        game: Game,
        nickname: String,
        level: Double,
        isEditorPresented: Bool
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Team-member editor state at transition \(generation)")
        let isSatisfied = teamMemberSnapshots.contains {
            $0.generation == generation
            && $0.horizontalSizeClass == sizeClass
            && $0.memberID == memberID
            && $0.game == game
            && $0.nickname == nickname
            && $0.level == level
            && $0.isEditorPresented == isEditorPresented
        }
        if isSatisfied {
            result.fulfill()
        } else {
            teamMemberWaiters.append(.init(
                generation: generation,
                sizeClass: sizeClass,
                memberID: memberID,
                game: game,
                nickname: nickname,
                level: level,
                isEditorPresented: isEditorPresented,
                expectation: result
            ))
        }
        return result
    }

    func expectTeamMemberEditorVisibility(_ isVisible: Bool) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Team-member editor visibility is \(isVisible)")
        if isTeamMemberEditorVisible == isVisible {
            result.fulfill()
        } else {
            teamMemberEditorVisibilityWaiters.append((isVisible, result))
        }
        return result
    }

    func expectDualTypeSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        game: Game,
        firstType: PokemonType,
        secondType: PokemonType
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Dual-type selections at transition \(generation)")
        dualTypeWaiters.append(.init(
            generation: generation,
            sizeClass: sizeClass,
            game: game,
            firstType: firstType,
            secondType: secondType,
            expectation: result
        ))
        return result
    }

    func isWaiting(forDualTypeSnapshot expectation: XCTestExpectation) -> Bool {
        dualTypeWaiters.contains { $0.expectation === expectation }
    }

    func expectBattleAssistantSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        game: Game,
        level: Double,
        pokemonName: String,
        formIndex: Int
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Battle Assistant state at transition \(generation)")
        battleAssistantWaiters.append(.init(
            generation: generation,
            sizeClass: sizeClass,
            game: game,
            level: level,
            pokemonName: pokemonName,
            formIndex: formIndex,
            expectation: result
        ))
        return result
    }

    func expectSheetVisibility(_ isVisible: Bool) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Root sheet visibility is \(isVisible)")
        if isRootSheetVisible == isVisible {
            result.fulfill()
        } else {
            sheetVisibilityWaiters.append((isVisible, result))
        }
        return result
    }

    func expectPokemonFilterVisibility(_ isVisible: Bool) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Mounted Pokémon filter visibility is \(isVisible)")
        if isPokemonFilterVisible == isVisible {
            result.fulfill()
        } else {
            pokemonFilterVisibilityWaiters.append((isVisible, result))
        }
        return result
    }

    func latestRootSnapshot(for generation: Int) -> ContentViewRootSnapshot? {
        rootSnapshots.last { $0.generation == generation }
    }

    func latestPokemonListSnapshot(for generation: Int) -> PokemonListContinuitySnapshot? {
        pokemonListSnapshots.last { $0.generation == generation }
    }

    func latestGeometry(for generation: Int) -> ContentViewGeometrySnapshot? {
        geometrySnapshots.last { $0.generation == generation }
    }

    func latestPokemonFilterGeometry(for generation: Int) -> PokemonFilterGeometrySnapshot? {
        pokemonFilterGeometrySnapshots.last { $0.generation == generation }
    }

    func latestTeamListSnapshot(for generation: Int) -> TeamListContinuitySnapshot? {
        teamListSnapshots.last { $0.generation == generation }
    }

    func latestTeamViewSnapshot(for generation: Int) -> TeamViewContinuitySnapshot? {
        teamViewSnapshots.last { $0.generation == generation }
    }

    func latestTeamMemberEditorSnapshot(for generation: Int) -> TeamMemberEditorContinuitySnapshot? {
        teamMemberEditorSnapshots.last { $0.generation == generation }
    }

    func latestTeamListCellGeometry(for generation: Int, teamID: UUID) -> TeamListCellGeometrySnapshot? {
        teamListCellGeometrySnapshots.last { $0.generation == generation && $0.teamID == teamID }
    }

    func latestTeamViewCellGeometry(for generation: Int, memberID: UUID) -> TeamViewCellGeometrySnapshot? {
        teamViewCellGeometrySnapshots.last { $0.generation == generation && $0.memberID == memberID }
    }

    func latestTeamMemberSnapshot(for generation: Int) -> TeamMemberContinuitySnapshot? {
        teamMemberSnapshots.last { $0.generation == generation }
    }

    func latestDualTypeSnapshot(for generation: Int) -> DualTypeContinuitySnapshot? {
        dualTypeSnapshots.last { $0.generation == generation }
    }

    func latestBattleAssistantSnapshot(for generation: Int) -> BattleAssistantContinuitySnapshot? {
        battleAssistantSnapshots.last { $0.generation == generation }
    }
}

func makeTeamMember(
    form: PokemonDetailForm,
    id: UUID,
    nickname: String,
    level: Int
) -> TeamMember {
    TeamMember(
        pokemon: form.pokemonName,
        formName: form.name,
        nickname: nickname,
        level: level,
        hp: .init(baseValue: form.baseStats.hp, ev: 0, iv: 0, isCalculated: true, value: 0),
        attack: .init(baseValue: form.baseStats.attack, ev: 0, iv: 0, isCalculated: true, value: 0),
        defense: .init(baseValue: form.baseStats.defense, ev: 0, iv: 0, isCalculated: true, value: 0),
        specialAttack: .init(baseValue: form.baseStats.specialAttack, ev: 0, iv: 0, isCalculated: true, value: 0),
        specialDefense: .init(baseValue: form.baseStats.specialDefense, ev: 0, iv: 0, isCalculated: true, value: 0),
        speed: .init(baseValue: form.baseStats.speed, ev: 0, iv: 0, isCalculated: true, value: 0),
        move1: nil,
        move2: nil,
        move3: nil,
        move4: nil,
        nature: nil,
        ability: nil,
        heldItem: nil,
        game: form.game,
        internalID: id
    )
}

@MainActor
private func attachHostedScreenshot(_ view: UIView, named name: String, to testCase: XCTestCase) {
    let image = UIGraphicsImageRenderer(bounds: view.bounds).image { _ in
        view.drawHierarchy(in: view.bounds, afterScreenUpdates: true)
    }
    let attachment = XCTAttachment(image: image)
    attachment.name = name
    attachment.lifetime = .keepAlways
    testCase.add(attachment)
}

@MainActor
/// Returns matching labels when they are visible and fully inside each clipping ancestor.
private func visibleRenderedTextFrames(
    matching text: String,
    in root: UIView,
    coordinateSpace: UIView
) -> [CGRect] {
    var frames: [CGRect] = []

    func visibleFrame(for label: UILabel) -> CGRect? {
        guard !label.bounds.isEmpty,
              (label.textColor?.cgColor.alpha ?? 1) > 0.01
        else {
            return nil
        }

        let frame = label.convert(label.bounds, to: coordinateSpace)
        var effectiveAlpha: CGFloat = 1
        var ancestor: UIView? = label

        while let view = ancestor {
            guard !view.isHidden else { return nil }
            effectiveAlpha *= view.alpha
            guard effectiveAlpha > 0.01 else { return nil }

            if view.clipsToBounds || view.layer.masksToBounds {
                let labelBounds = label.convert(label.bounds, to: view)
                guard view.bounds.contains(labelBounds) else { return nil }
            }

            if view === coordinateSpace {
                let labelBounds = label.convert(label.bounds, to: view)
                return view.bounds.contains(labelBounds) ? frame : nil
            }

            ancestor = view.superview
        }

        return nil
    }

    func collect(_ view: UIView) {
        if let label = view as? UILabel,
           (label.text == text || label.attributedText?.string == text),
           let frame = visibleFrame(for: label) {
            frames.append(frame)
        }

        view.subviews.forEach(collect)
    }

    collect(root)
    return frames
}

@MainActor
private func attachHostedLayoutEvidence(_ value: String, named name: String, to testCase: XCTestCase) {
    let attachment = XCTAttachment(string: value)
    attachment.name = name
    attachment.lifetime = .keepAlways
    testCase.add(attachment)
}

final class IsolatedUserDefaults {

    let suiteName = "com.danielbyon.pokedex.tests.layout-continuity.\(UUID().uuidString)"
    let defaults: UserDefaults

    init() {
        guard let defaults = UserDefaults(suiteName: suiteName) else {
            fatalError("Unable to create isolated layout-continuity defaults")
        }
        defaults.removePersistentDomain(forName: suiteName)
        self.defaults = defaults
    }

    func cleanUp() {
        defaults.removePersistentDomain(forName: suiteName)
    }
}

@MainActor
private func waitForHostedAnimationsToSettle(
    in view: UIView,
    timeout: TimeInterval = 3
) async -> Bool {
    func containsAnimations(in layer: CALayer) -> Bool {
        if !(layer.animationKeys() ?? []).isEmpty {
            return true
        }
        for sublayer in layer.sublayers ?? [] where containsAnimations(in: sublayer) {
            return true
        }
        return false
    }

    let deadline = CACurrentMediaTime() + timeout
    var settledIntervals = 0
    while CACurrentMediaTime() < deadline {
        if containsAnimations(in: view.layer) {
            settledIntervals = 0
        } else {
            settledIntervals += 1
            if settledIntervals == 5 {
                return true
            }
        }
        try? await Task.sleep(for: .milliseconds(20))
    }
    return !containsAnimations(in: view.layer)
}

/// Keeps one SwiftUI root mounted across test resizes and clears presentations before teardown.
@MainActor
final class HostedContentView<Root: View> {

    let hostingController: UIHostingController<Root>
    let container: UIViewController
    let widthConstraint: NSLayoutConstraint
    let heightConstraint: NSLayoutConstraint
    let window: UIWindow

    init(rootView: Root, size: CGSize) throws {
        let hostingController = UIHostingController(rootView: rootView)
        let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
        let windowScene = try XCTUnwrap(
            scenes.first(where: { $0.activationState == .foregroundActive }) ?? scenes.first,
            "The hosted continuity test requires an active app window scene."
        )
        let window = UIWindow(windowScene: windowScene)
        let container = UIViewController()
        container.loadViewIfNeeded()
        container.view.backgroundColor = .systemBackground
        container.addChild(hostingController)
        hostingController.view.translatesAutoresizingMaskIntoConstraints = false
        container.view.addSubview(hostingController.view)
        let widthConstraint = hostingController.view.widthAnchor.constraint(equalToConstant: size.width)
        let heightConstraint = hostingController.view.heightAnchor.constraint(equalToConstant: size.height)
        NSLayoutConstraint.activate([
            widthConstraint,
            heightConstraint,
            hostingController.view.centerXAnchor.constraint(equalTo: container.view.centerXAnchor),
            hostingController.view.centerYAnchor.constraint(equalTo: container.view.centerYAnchor)
        ])
        hostingController.didMove(toParent: container)
        window.rootViewController = container
        window.makeKeyAndVisible()

        self.hostingController = hostingController
        self.container = container
        self.widthConstraint = widthConstraint
        self.heightConstraint = heightConstraint
        self.window = window
    }

    func remove() {
        hostingController.dismiss(animated: false)
        hostingController.willMove(toParent: nil)
        hostingController.view.removeFromSuperview()
        hostingController.removeFromParent()
        window.isHidden = true
        window.rootViewController = nil
    }
}

@MainActor
private func mountedContentSize(in hostingController: UIViewController) -> CGSize {
    hostingController.view.layoutIfNeeded()
    return hostingController.view.safeAreaLayoutGuide.layoutFrame.size
}

@MainActor
private func assertMountedContentGeometry(
    _ snapshot: ContentViewGeometrySnapshot,
    in hostingController: UIViewController,
    expectedSizeClass: UserInterfaceSizeClass,
    file: StaticString = #filePath,
    line: UInt = #line
) {
    let hostView = hostingController.view!
    hostView.layoutIfNeeded()
    let currentContentFrame = hostView.safeAreaLayoutGuide.layoutFrame
    let expectedTraitSizeClass: UIUserInterfaceSizeClass
    switch expectedSizeClass {
    case .compact:
        expectedTraitSizeClass = .compact
    case .regular:
        expectedTraitSizeClass = .regular
    @unknown default:
        expectedTraitSizeClass = .unspecified
    }

    XCTAssertEqual(snapshot.size.width, currentContentFrame.width, accuracy: 1, file: file, line: line)
    XCTAssertEqual(snapshot.size.height, currentContentFrame.height, accuracy: 1, file: file, line: line)
    XCTAssertEqual(snapshot.frame.size, snapshot.size, file: file, line: line)
    XCTAssertEqual(snapshot.horizontalSizeClass, expectedSizeClass, file: file, line: line)
    XCTAssertEqual(
        hostingController.traitCollection.horizontalSizeClass,
        expectedTraitSizeClass,
        file: file,
        line: line
    )
}

@MainActor
private func resize(
    _ hostingController: UIViewController,
    container: UIViewController,
    widthConstraint: NSLayoutConstraint,
    heightConstraint: NSLayoutConstraint,
    to size: CGSize,
    sizeClass: UserInterfaceSizeClass
) {
    let traitSizeClass: UIUserInterfaceSizeClass
    switch sizeClass {
    case .compact:
        traitSizeClass = .compact
    case .regular:
        traitSizeClass = .regular
    @unknown default:
        traitSizeClass = .unspecified
    }
    hostingController.traitOverrides.horizontalSizeClass = traitSizeClass
    widthConstraint.constant = size.width
    heightConstraint.constant = size.height
    hostingController.view.setNeedsLayout()
    hostingController.view.layoutIfNeeded()
    container.view.setNeedsLayout()
    container.view.layoutIfNeeded()
}

@MainActor
final class InMemoryPurchaseStateCloudStore: PurchaseStateCloudStore {

    let notificationObject: AnyObject = NSObject()
    private(set) var value: Int64
    private(set) var readKeys: [String] = []
    private(set) var writtenKeys: [String] = []
    private(set) var writtenValues: [Int64] = []
    private(set) var synchronizeCount = 0
    var onRead: ((String) -> Void)?

    init(value: Int64) {
        self.value = value
    }

    func longLong(forKey key: String) -> Int64 {
        readKeys.append(key)
        onRead?(key)
        return value
    }

    func set(_ value: Int64, forKey key: String) {
        self.value = value
        writtenKeys.append(key)
        writtenValues.append(value)
    }

    func synchronize() -> Bool {
        synchronizeCount += 1
        return true
    }
}

@MainActor
private struct AppGroupPreferenceObservationView: View {
    @AppStorage private var isEnabled: Bool

    let onAppear: () -> Void
    let onChange: (Bool) -> Void

    init(key: String, onAppear: @escaping () -> Void, onChange: @escaping (Bool) -> Void) {
        _isEnabled = AppStorage(wrappedValue: false, key, store: .appGroup)
        self.onAppear = onAppear
        self.onChange = onChange
    }

    var body: some View {
        Text(isEnabled ? "enabled" : "disabled")
            .onAppear(perform: onAppear)
            .onChange(of: isEnabled) { _, value in onChange(value) }
    }
}

final class TeamWriteNotifications: Sendable {
    private let counts = Mutex<[Int]>([])

    var writeCounts: [Int] {
        counts.withLock { $0 }
    }

    @discardableResult
    func record(writeCount: Int) -> Int {
        counts.withLock {
            $0.append(writeCount)
            return $0.count
        }
    }
}

final class RecordingTeamStorage: TeamStorage, @unchecked Sendable {
    // The lock protects every access to the recorded teams and save count.
    private let lock = NSLock()
    private var teamsByGame: [Game: [Team]]
    private var savesByGame: [Game: Int] = [:]

    init(teamsByGame: [Game: [Team]] = [:]) {
        self.teamsByGame = teamsByGame
    }

    var saveCount: Int {
        lock.withLock { savesByGame.values.reduce(0, +) }
    }

    var writesByGame: [Game: Int] {
        lock.withLock { savesByGame }
    }

    func loadTeams(forGame game: Game) -> [Team]? {
        lock.withLock { teamsByGame[game] }
    }

    func saveTeams(_ teams: [Team], forGame game: Game) {
        lock.withLock {
            teamsByGame[game] = teams
            savesByGame[game, default: 0] += 1
        }
    }

    func savedTeams(for game: Game) -> [Team]? {
        lock.withLock { teamsByGame[game] }
    }
}
