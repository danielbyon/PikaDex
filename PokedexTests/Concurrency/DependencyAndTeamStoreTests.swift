import Combine
import Foundation
import Dependencies
@testable import PokedexCore
import StoreKit
import SwiftUI
import UIKit
import XCTest
@testable import PikaDex

@MainActor
final class DependencyAndTeamStoreTests: XCTestCase {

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

                return (
                    appSettings: resolvedSettings,
                    purchasedProductState: resolvedPurchaseState,
                    storeClientReference: resolvedStoreClient,
                    teamStore: resolvedTeamStore,
                    pokedexDataStore: resolvedPokedexDataStore,
                    userDataDataStore: resolvedUserDataDataStore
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
        let hostingController = UIHostingController(rootView: rootView)
        let compactSize = CGSize(width: 390, height: 844)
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
        let widthConstraint = hostingController.view.widthAnchor.constraint(equalToConstant: compactSize.width)
        let heightConstraint = hostingController.view.heightAnchor.constraint(equalToConstant: compactSize.height)
        NSLayoutConstraint.activate([
            widthConstraint,
            heightConstraint,
            hostingController.view.centerXAnchor.constraint(equalTo: container.view.centerXAnchor),
            hostingController.view.centerYAnchor.constraint(equalTo: container.view.centerYAnchor)
        ])
        hostingController.didMove(toParent: container)
        window.rootViewController = container
        window.makeKeyAndVisible()
        defer {
            hostingController.willMove(toParent: nil)
            hostingController.view.removeFromSuperview()
            hostingController.removeFromParent()
            window.isHidden = true
            window.rootViewController = nil
        }

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: .settings,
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
            sortOrder: .descending
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            width: compactSize.width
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
        await fulfillment(of: [initialRoot, initialList, initialGeometry, initialSheet], timeout: 5)

        let initialNavigationStore = try XCTUnwrap(recorder.navigationStore)
        let initialSheetState = try XCTUnwrap(recorder.sheetState)
        let initialPokemonListViewModel = try XCTUnwrap(recorder.pokemonListViewModel)
        let initialNavigationID = ObjectIdentifier(initialNavigationStore)
        let initialSheetID = ObjectIdentifier(initialSheetState)
        let initialListID = ObjectIdentifier(initialPokemonListViewModel)

        for (generation, size, sizeClass) in [
            (1, CGSize(width: 1024, height: 768), UserInterfaceSizeClass.regular),
            (2, compactSize, UserInterfaceSizeClass.compact)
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
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                width: size.width
            )
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            await fulfillment(of: [rootChanged, listChanged, geometryChanged], timeout: 5)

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

    func testContentViewPreservesTeamMemberEditorValuesAcrossResizing() async throws {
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

        let teamID = UUID(uuidString: "00000000-0000-0000-0000-000000000024")!
        var member = TeamMember(pokemonForm: pikachuForm)
        member.nickname = "Starting nickname"
        member.level = 61
        let team = Team(name: "Continuity", members: [member], internalID: teamID)
        let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), debounceInterval: 60)
        let dependencyScope = AppDependencyScope(
            storeClientReference: StoreClientReference(TestStoreClient())
        )
        let viewModel = dependencyScope.withValues(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            TeamMemberViewModel(teamMember: member, team: team)
        }
        let route = Route.content(.teamMember(
            game: .sword,
            teamID: teamID,
            memberID: member.internalID,
            viewModel: viewModel
        ))
        let editedNickname = "Resized draft"
        let editedLevel = 47.0
        let recorder = AdaptiveContinuityRecorder()
        var didConfigureRoot = false
        var didConfigureMember = false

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
                    actions.setNavigationPath([route])
                }
            },
            onTeamMemberSnapshot: recorder.record,
            onTeamMemberActionsReady: { actions in
                guard !didConfigureMember else { return }
                didConfigureMember = true
                recorder.teamMemberViewModel = actions.viewModel
                Task { @MainActor in
                    await Task.yield()
                    actions.setNickname(editedNickname)
                    actions.setLevel(editedLevel)
                    actions.presentEditor()
                }
            },
            onTeamMemberEditorVisibility: recorder.recordTeamMemberEditorVisibility
        )
        let rootView = dependencyScope.rootView(
            appSettings: settings,
            purchasedProductState: purchaseHarness.state,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ) {
            ContentView(continuity: continuity)
        }
        let hostingController = UIHostingController(rootView: rootView)
        let compactSize = CGSize(width: 390, height: 844)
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
        let widthConstraint = hostingController.view.widthAnchor.constraint(equalToConstant: compactSize.width)
        let heightConstraint = hostingController.view.heightAnchor.constraint(equalToConstant: compactSize.height)
        NSLayoutConstraint.activate([
            widthConstraint,
            heightConstraint,
            hostingController.view.centerXAnchor.constraint(equalTo: container.view.centerXAnchor),
            hostingController.view.centerYAnchor.constraint(equalTo: container.view.centerYAnchor)
        ])
        hostingController.didMove(toParent: container)
        window.rootViewController = container
        window.makeKeyAndVisible()
        defer {
            hostingController.willMove(toParent: nil)
            hostingController.view.removeFromSuperview()
            hostingController.removeFromParent()
            window.isHidden = true
            window.rootViewController = nil
        }

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil,
            selectedGame: .sword
        )
        let initialMember = recorder.expectTeamMemberSnapshot(
            generation: 0,
            sizeClass: .compact,
            memberID: member.internalID,
            game: .sword,
            nickname: editedNickname,
            level: editedLevel,
            isEditorPresented: true
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            width: compactSize.width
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
        await fulfillment(of: [initialRoot, initialMember, initialGeometry, editorVisible], timeout: 5)

        let initialRootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 0))
        let initialMemberSnapshot = try XCTUnwrap(recorder.latestTeamMemberSnapshot(for: 0))
        let initialNavigationID = initialRootSnapshot.navigationStoreID
        let initialSheetID = initialRootSnapshot.sheetStateID
        let initialViewModelID = initialMemberSnapshot.viewModelID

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
            let memberChanged = recorder.expectTeamMemberSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                memberID: member.internalID,
                game: .sword,
                nickname: editedNickname,
                level: editedLevel,
                isEditorPresented: true
            )
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                width: size.width
            )
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            await fulfillment(of: [rootChanged, memberChanged, geometryChanged], timeout: 5)

            let rootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: generation))
            let memberSnapshot = try XCTUnwrap(recorder.latestTeamMemberSnapshot(for: generation))
            XCTAssertEqual(rootSnapshot.navigationStoreID, initialNavigationID)
            XCTAssertEqual(rootSnapshot.sheetStateID, initialSheetID)
            XCTAssertEqual(rootSnapshot.navigationPathCount, 1)
            XCTAssertEqual(rootSnapshot.selectedGame, .sword)
            XCTAssertEqual(memberSnapshot.viewModelID, initialViewModelID)
            XCTAssertEqual(memberSnapshot.memberID, member.internalID)
            XCTAssertEqual(memberSnapshot.game, .sword)
            XCTAssertEqual(memberSnapshot.pokemonName, "Pikachu")
            XCTAssertEqual(memberSnapshot.formName, "Pikachu")
            XCTAssertEqual(memberSnapshot.nickname, editedNickname)
            XCTAssertEqual(memberSnapshot.level, editedLevel)
            XCTAssertTrue(memberSnapshot.isEditorPresented)
            XCTAssertTrue(recorder.isTeamMemberEditorVisible)
            XCTAssertNotNil(recorder.teamMemberViewModel)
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
        let hostingController = UIHostingController(rootView: rootView)
        let compactSize = CGSize(width: 390, height: 844)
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
        let widthConstraint = hostingController.view.widthAnchor.constraint(equalToConstant: compactSize.width)
        let heightConstraint = hostingController.view.heightAnchor.constraint(equalToConstant: compactSize.height)
        NSLayoutConstraint.activate([
            widthConstraint,
            heightConstraint,
            hostingController.view.centerXAnchor.constraint(equalTo: container.view.centerXAnchor),
            hostingController.view.centerYAnchor.constraint(equalTo: container.view.centerYAnchor)
        ])
        hostingController.didMove(toParent: container)
        window.rootViewController = container
        window.makeKeyAndVisible()
        defer {
            hostingController.willMove(toParent: nil)
            hostingController.view.removeFromSuperview()
            hostingController.removeFromParent()
            window.isHidden = true
            window.rootViewController = nil
        }

        let initialRoot = recorder.expectRootSnapshot(
            generation: 0,
            sizeClass: .compact,
            pathCount: 1,
            sheet: nil
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            width: compactSize.width
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        await fulfillment(of: [initialRoot, initialGeometry], timeout: 5)

        let originalNavigationID = try XCTUnwrap(recorder.latestRootSnapshot(for: 0)).navigationStoreID
        XCTAssertNotNil(recorder.navigationStore)

        recorder.generation = 1
        let remountedRoot = recorder.expectRootSnapshot(
            generation: 1,
            sizeClass: .compact,
            pathCount: 0,
            sheet: nil
        )
        let remountedGeometry = recorder.expectGeometry(
            generation: 1,
            sizeClass: .compact,
            width: compactSize.width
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
        await fulfillment(of: [remountedRoot, remountedGeometry], timeout: 5)

        let remountedSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 1))
        XCTAssertEqual(remountedSnapshot.navigationPathCount, 0)
        XCTAssertTrue(
            recorder.navigationStore == nil || remountedSnapshot.navigationStoreID != originalNavigationID,
            "A root remount must be detected even if ObjectIdentifier is reused after deallocation."
        )
    }

    func testContentViewPreservesDualTypeSelectionsAcrossResizing() async throws {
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
        var didConfigureRoot = false
        var didConfigureDualTypes = false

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
                    actions.setNavigationPath([.tab(.dualType)])
                }
            },
            onDualTypeSnapshot: recorder.record,
            onDualTypeActionsReady: { actions in
                guard !didConfigureDualTypes else { return }
                didConfigureDualTypes = true
                Task { @MainActor in
                    await Task.yield()
                    actions.setFirstType(.water)
                    actions.setSecondType(.ground)
                }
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
        let hostingController = UIHostingController(rootView: rootView)
        let compactSize = CGSize(width: 390, height: 844)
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
        let widthConstraint = hostingController.view.widthAnchor.constraint(equalToConstant: compactSize.width)
        let heightConstraint = hostingController.view.heightAnchor.constraint(equalToConstant: compactSize.height)
        NSLayoutConstraint.activate([
            widthConstraint,
            heightConstraint,
            hostingController.view.centerXAnchor.constraint(equalTo: container.view.centerXAnchor),
            hostingController.view.centerYAnchor.constraint(equalTo: container.view.centerYAnchor)
        ])
        hostingController.didMove(toParent: container)
        window.rootViewController = container
        window.makeKeyAndVisible()
        defer {
            hostingController.willMove(toParent: nil)
            hostingController.view.removeFromSuperview()
            hostingController.removeFromParent()
            window.isHidden = true
            window.rootViewController = nil
        }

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
            firstType: .water,
            secondType: .ground
        )
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            width: compactSize.width
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        await fulfillment(of: [initialRoot, initialTypes, initialGeometry], timeout: 5)

        let initialRootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: 0))
        let initialTypeSnapshot = try XCTUnwrap(recorder.latestDualTypeSnapshot(for: 0))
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
            let typesChanged = recorder.expectDualTypeSnapshot(
                generation: generation,
                sizeClass: sizeClass,
                firstType: .water,
                secondType: .ground
            )
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                width: size.width
            )
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            await fulfillment(of: [rootChanged, typesChanged, geometryChanged], timeout: 5)

            let rootSnapshot = try XCTUnwrap(recorder.latestRootSnapshot(for: generation))
            let typeSnapshot = try XCTUnwrap(recorder.latestDualTypeSnapshot(for: generation))
            XCTAssertEqual(rootSnapshot.navigationStoreID, initialNavigationID)
            XCTAssertEqual(rootSnapshot.sheetStateID, initialSheetID)
            XCTAssertEqual(rootSnapshot.navigationPathCount, 1)
            XCTAssertEqual(rootSnapshot.selectedGame, .sword)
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
        let hostingController = UIHostingController(rootView: rootView)
        let compactSize = CGSize(width: 390, height: 844)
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
        let widthConstraint = hostingController.view.widthAnchor.constraint(equalToConstant: compactSize.width)
        let heightConstraint = hostingController.view.heightAnchor.constraint(equalToConstant: compactSize.height)
        NSLayoutConstraint.activate([
            widthConstraint,
            heightConstraint,
            hostingController.view.centerXAnchor.constraint(equalTo: container.view.centerXAnchor),
            hostingController.view.centerYAnchor.constraint(equalTo: container.view.centerYAnchor)
        ])
        hostingController.didMove(toParent: container)
        window.rootViewController = container
        window.makeKeyAndVisible()
        defer {
            hostingController.willMove(toParent: nil)
            hostingController.view.removeFromSuperview()
            hostingController.removeFromParent()
            window.isHidden = true
            window.rootViewController = nil
        }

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
        let initialGeometry = recorder.expectGeometry(
            generation: 0,
            sizeClass: .compact,
            width: compactSize.width
        )
        resize(
            hostingController,
            container: container,
            widthConstraint: widthConstraint,
            heightConstraint: heightConstraint,
            to: compactSize,
            sizeClass: .compact
        )
        await fulfillment(of: [initialRoot, initialAssistant, initialGeometry], timeout: 5)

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
            let geometryChanged = recorder.expectGeometry(
                generation: generation,
                sizeClass: sizeClass,
                width: size.width
            )
            resize(
                hostingController,
                container: container,
                widthConstraint: widthConstraint,
                heightConstraint: heightConstraint,
                to: size,
                sizeClass: sizeClass
            )
            await fulfillment(of: [rootChanged, assistantChanged, geometryChanged], timeout: 5)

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

    func testExplicitFlushPersistsLatestSnapshotSynchronously() {
        let storage = RecordingTeamStorage()
        let store = DefaultTeamStore(storage: storage, debounceInterval: 60)
        store.setTeams([Team(name: "Old")], forGame: .sword)
        store.setTeams([Team(name: "Latest")], forGame: .sword)

        store.flushPendingWrites()

        XCTAssertEqual(storage.savedTeams(for: .sword)?.map(\.name), ["Latest"])
        XCTAssertEqual(storage.saveCount, 1)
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

    func testAccessibilityHomeGridMinimumFitsCompactViewportAfterPadding() {
        let compactViewportWidth: CGFloat = 320
        let horizontalPadding: CGFloat = 16

        XCTAssertLessThanOrEqual(
            ContentView.accessibilityHomeGridMinimumWidth,
            compactViewportWidth - (horizontalPadding * 2)
        )
    }

    func testImmutableNumberFormatsPreserveDisplayOutput() {
        XCTAssertEqual(PokedexNumberFormat.twoDigit.format(1), "01")
        XCTAssertEqual(PokedexNumberFormat.pokemonIndex.format(25), "025")
        XCTAssertEqual(PokedexNumberFormat.oneDecimal.format(87.5), "87.5")
        XCTAssertEqual(PokedexNumberFormat.wholeNumber.format(2), "2")
    }
}

private final class TestStoreClient: StoreClientProtocol {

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

@MainActor
private final class AdaptiveContinuityRecorder {

    private struct RootWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let pathCount: Int
        let sheet: ContentViewSheet?
        let selectedGame: Game?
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
        let expectation: XCTestExpectation
    }

    private struct GeometryWaiter {
        let generation: Int
        let sizeClass: UserInterfaceSizeClass
        let width: CGFloat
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

    private var rootWaiters: [RootWaiter] = []
    private var pokemonListWaiters: [PokemonListWaiter] = []
    private var geometryWaiters: [GeometryWaiter] = []
    private var sheetVisibilityWaiters: [(Bool, XCTestExpectation)] = []
    private var teamMemberWaiters: [TeamMemberWaiter] = []
    private var teamMemberEditorVisibilityWaiters: [(Bool, XCTestExpectation)] = []
    private var dualTypeWaiters: [DualTypeWaiter] = []
    private var battleAssistantWaiters: [BattleAssistantWaiter] = []

    var generation = 0
    weak var navigationStore: AnyObject?
    weak var sheetState: AnyObject?
    weak var pokemonListViewModel: AnyObject?
    weak var teamMemberViewModel: AnyObject?
    weak var battleAssistantViewModel: AnyObject?
    private(set) var rootSnapshots: [ContentViewRootSnapshot] = []
    private(set) var pokemonListSnapshots: [PokemonListContinuitySnapshot] = []
    private(set) var geometrySnapshots: [ContentViewGeometrySnapshot] = []
    private(set) var teamMemberSnapshots: [TeamMemberContinuitySnapshot] = []
    private(set) var dualTypeSnapshots: [DualTypeContinuitySnapshot] = []
    private(set) var battleAssistantSnapshots: [BattleAssistantContinuitySnapshot] = []
    private(set) var isRootSheetVisible = false
    private(set) var isTeamMemberEditorVisible = false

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
        }
        pokemonListWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
        fulfilled.forEach { $0.expectation.fulfill() }
    }

    func record(_ snapshot: ContentViewGeometrySnapshot) {
        geometrySnapshots.append(snapshot)
        let fulfilled = geometryWaiters.filter {
            $0.generation == snapshot.generation
            && $0.sizeClass == snapshot.horizontalSizeClass
            && abs($0.width - snapshot.size.width) < 2
        }
        geometryWaiters.removeAll { waiter in fulfilled.contains { $0.expectation === waiter.expectation } }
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

    func recordSheetVisibility(_ isVisible: Bool) {
        isRootSheetVisible = isVisible
        let fulfilled = sheetVisibilityWaiters.filter { $0.0 == isVisible }
        sheetVisibilityWaiters.removeAll { waiter in fulfilled.contains { $0.1 === waiter.1 } }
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
        rootWaiters.append(.init(
            generation: generation,
            sizeClass: sizeClass,
            pathCount: pathCount,
            sheet: sheet,
            selectedGame: selectedGame,
            expectation: result
        ))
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
        sortOrder: PokedexCore.SortOrder? = nil
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Pokémon list state at transition \(generation)")
        pokemonListWaiters.append(.init(
            generation: generation,
            sizeClass: sizeClass,
            query: query,
            selectedTab: selectedTab,
            filterGame: filterGame,
            filterPokedex: filterPokedex,
            sortBy: sortBy,
            sortOrder: sortOrder,
            expectation: result
        ))
        return result
    }

    func expectGeometry(generation: Int, sizeClass: UserInterfaceSizeClass, width: CGFloat) -> XCTestExpectation {
        let result = XCTestExpectation(description: "ContentView geometry at transition \(generation)")
        geometryWaiters.append(.init(
            generation: generation,
            sizeClass: sizeClass,
            width: width,
            expectation: result
        ))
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
        return result
    }

    func expectTeamMemberEditorVisibility(_ isVisible: Bool) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Team-member editor visibility is \(isVisible)")
        teamMemberEditorVisibilityWaiters.append((isVisible, result))
        return result
    }

    func expectDualTypeSnapshot(
        generation: Int,
        sizeClass: UserInterfaceSizeClass,
        firstType: PokemonType,
        secondType: PokemonType
    ) -> XCTestExpectation {
        let result = XCTestExpectation(description: "Dual-type selections at transition \(generation)")
        dualTypeWaiters.append(.init(
            generation: generation,
            sizeClass: sizeClass,
            firstType: firstType,
            secondType: secondType,
            expectation: result
        ))
        return result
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
        sheetVisibilityWaiters.append((isVisible, result))
        return result
    }

    func latestRootSnapshot(for generation: Int) -> ContentViewRootSnapshot? {
        rootSnapshots.last { $0.generation == generation }
    }

    func latestPokemonListSnapshot(for generation: Int) -> PokemonListContinuitySnapshot? {
        pokemonListSnapshots.last { $0.generation == generation }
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

private final class IsolatedUserDefaults {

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

private final class RecordingTeamStorage: TeamStorage, @unchecked Sendable {
    // The lock protects every access to the recorded teams and save count.
    private let lock = NSLock()
    private var teamsByGame: [Game: [Team]] = [:]
    private var saves = 0

    var saveCount: Int {
        lock.withLock { saves }
    }

    func loadTeams(forGame game: Game) -> [Team]? {
        lock.withLock { teamsByGame[game] }
    }

    func saveTeams(_ teams: [Team], forGame game: Game) {
        lock.withLock {
            teamsByGame[game] = teams
            saves += 1
        }
    }

    func savedTeams(for game: Game) -> [Team]? {
        lock.withLock { teamsByGame[game] }
    }
}
