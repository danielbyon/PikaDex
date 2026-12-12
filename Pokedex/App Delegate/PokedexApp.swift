//
//  AppDelegate.swift
//  Pokedex
//
//  Created by Daniel Byon on 11/11/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import Dependencies
import AppSupport
import PokedexCore
import StoreKit
import SwiftUI
import UIKit

@main
struct PokedexApp: App {

    @Environment(\.scenePhase) private var scenePhase
    @State private var isShowingUpdateMessage = false
    /// These app-owned models are created once by SwiftUI and injected by identity
    /// into every dependency scope constructed for the root hierarchy.
    @StateObject private var appSettings: AppSettings
    @StateObject private var purchasedProductState: PurchasedProductState
    @UIApplicationDelegateAdaptor var appDelegate: AppDelegate
    private let appLaunchProfile: AppLaunchProfile
    private let persistenceStores: PersistenceStores
    private let teamStore: DefaultTeamStore
    private let appDependencyScope: AppDependencyScope
    private let storeClientRequestLifetime: StoreClientRequestLifetime

    init() {
        let appGroupDefaults = UserDefaults.appGroup
        let testProfileDataDirectory = Self.testProfileDataDirectoryURL
        let appLaunchProfile: AppLaunchProfile
        do {
            appLaunchProfile = try AppLaunchProfile.initialize(
                environment: ProcessInfo.processInfo.environment,
                appGroupDefaults: appGroupDefaults
            ) {
                guard let standardDomain = Bundle.main.bundleIdentifier else {
                    throw AppLaunchProfileError.unsafeResetLocation
                }
                try AppLaunchProfile.resetApplicationState(
                    appGroupDefaults: appGroupDefaults,
                    standardDefaults: .standard,
                    standardDomain: standardDomain,
                    userDataDirectoryURL: testProfileDataDirectory
                )
            }
        } catch {
            fatalError("PikaDex could not initialize its app profile: \(error.localizedDescription)")
        }
        self.appLaunchProfile = appLaunchProfile

        let appSettings = AppSettings(userDefaults: appGroupDefaults)
        let purchasedProductState = appLaunchProfile.isIsolatedForTesting
            ? PurchasedProductState.makeIsolatedForTesting(appGroupDefaults: appGroupDefaults)
            : PurchasedProductState.applicationDefault()
        _appSettings = StateObject(wrappedValue: appSettings)
        _purchasedProductState = StateObject(wrappedValue: purchasedProductState)

        do {
            let persistenceStores = try appLaunchProfile.isIsolatedForTesting
                ? PersistenceBootstrap.makeBundledCatalogForTesting(
                    userDataDirectoryURL: testProfileDataDirectory
                )
                : PersistenceBootstrap.production()
            self.persistenceStores = persistenceStores
            teamStore = DefaultTeamStore(storage: DependencyValues().teamStorage)
            let storeClient = appLaunchProfile.isIsolatedForTesting
                ? StoreClient.makeIsolatedForTesting(productIdentifiers: PokepediaProduct.allProducts)
                : StoreClient(productIdentifiers: PokepediaProduct.allProducts)
            appDependencyScope = AppDependencyScope(
                storeClientReference: StoreClientReference(storeClient)
            )
            storeClientRequestLifetime = StoreClientRequestLifetime(coordinator: storeClient.coordinator)
        } catch {
            let message = [
                (error as? LocalizedError)?.errorDescription
                    ?? "PikaDex could not initialize its data stores.",
                (error as? PersistenceBootstrapError)?.generatedDatabaseSetupInstruction
            ]
            .compactMap { $0 }
            .joined(separator: "\n")
            debugPrint(message)
            fatalError(message)
        }
        appDelegate.recordsAppLaunchForReview = !appLaunchProfile.isIsolatedForTesting
    }

    private static var testProfileDataDirectoryURL: URL {
        FileManager.default.urls(for: .applicationSupportDirectory, in: .userDomainMask)[0]
            .appendingPathComponent("PikaDex Test Profile Data", isDirectory: true)
    }

    private var hasDisplayedUpdateMessage: Bool {
        get { UserDefaults.standard.bool(forKey: hasDisplayedUpdateMessageKey) }
        nonmutating set { UserDefaults.standard.set(newValue, forKey: hasDisplayedUpdateMessageKey) }
    }

    private var hasDisplayedUpdateMessageKey: String {
        if let appVersion = AppConstants.appVersion {
            return "hasDisplayedUpdateMessageForVersion-\(appVersion)"
        } else {
            assertionFailure()
            return "hasDisplayedUpdateMessageForVersion"
        }
    }

    var body: some Scene {
        WindowGroup {
            // Re-entering this closure during root-view recreation reuses the
            // StateObject-backed instances instead of constructing new defaults.
            appDependencyScope.rootView(
                appSettings: appSettings,
                purchasedProductState: purchasedProductState,
                teamStore: teamStore,
                persistenceStores: persistenceStores
            ) {
                ContentView(isTestProfileActive: appLaunchProfile.isIsolatedForTesting)
                    .colorSchemeModifier()
                    .sheet(isPresented: $isShowingUpdateMessage) {
                        hasDisplayedUpdateMessage = true
                    } content: {
                        UpdateMessageView()
                            .colorSchemeModifier()
                    }
                    .onAppear {
                        if !appLaunchProfile.isIsolatedForTesting && !hasDisplayedUpdateMessage {
                            isShowingUpdateMessage = true
                        }
                    }
                    .flushTeamWritesOnBackground(scenePhase: scenePhase, teamStore: teamStore)
            }
        }
    }

}

@MainActor
func flushPendingTeamWrites(for phase: ScenePhase, teamStore: any TeamStore) {
    if phase == .background {
        teamStore.flushPendingWrites()
    }
}

extension View {

    @MainActor
    func flushTeamWritesOnBackground(scenePhase: ScenePhase, teamStore: any TeamStore) -> some View {
        onChange(of: scenePhase) { _, phase in
            flushPendingTeamWrites(for: phase, teamStore: teamStore)
        }
    }

}

/// Carries the app-owned instances into deferred SwiftUI construction.
@MainActor
struct AppDependencyContext {

    let appSettings: AppSettings
    let purchasedProductState: PurchasedProductState
    let storeClientReference: StoreClientReference
    let teamStore: DefaultTeamStore
    let persistenceStores: PersistenceStores?

    /// Runs an operation with the instances owned by this app composition.
    func withValues<R>(_ operation: () -> R) -> R {
        withDependencies({
            $0.appSettings = appSettings
            $0.purchasedProductState = purchasedProductState
            $0.storeClient = storeClientReference
            $0.teamStore = teamStore
            if let persistenceStores {
                $0.pokedexDataStore = persistenceStores.pokedex
                $0.userDataDataStore = persistenceStores.userData
                $0.nativeCatalogDatabase = persistenceStores.nativeCatalog
            }
        }, operation: operation)
    }
}

private struct AppDependencyContextKey: EnvironmentKey {
    static let defaultValue: AppDependencyContext? = nil
}

extension EnvironmentValues {

    /// The app context forwarded to views built after root composition.
    var appDependencyContext: AppDependencyContext? {
        get { self[AppDependencyContextKey.self] }
        set { self[AppDependencyContextKey.self] = newValue }
    }
}

/// Installs app-owned models and stores into each root dependency scope.
@MainActor
struct AppDependencyScope {

    /// Reused whenever SwiftUI creates a new dependency scope for the root.
    let storeClientReference: StoreClientReference

    /// Runs an operation with the exact app-owned dependency instances.
    func withValues<R>(
        appSettings: AppSettings,
        purchasedProductState: PurchasedProductState,
        teamStore: DefaultTeamStore,
        persistenceStores: PersistenceStores,
        operation: () -> R
    ) -> R {
        context(
            appSettings: appSettings,
            purchasedProductState: purchasedProductState,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        ).withValues(operation)
    }

    /// Adds the app context for later navigation and presentation builders.
    func rootView<Content: View>(
        appSettings: AppSettings,
        purchasedProductState: PurchasedProductState,
        teamStore: DefaultTeamStore,
        persistenceStores: PersistenceStores,
        @ViewBuilder content: () -> Content
    ) -> some View {
        let context = context(
            appSettings: appSettings,
            purchasedProductState: purchasedProductState,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        )
        return context.withValues {
            content()
                .environment(\.appDependencyContext, context)
        }
    }

    private func context(
        appSettings: AppSettings,
        purchasedProductState: PurchasedProductState,
        teamStore: DefaultTeamStore,
        persistenceStores: PersistenceStores
    ) -> AppDependencyContext {
        AppDependencyContext(
            appSettings: appSettings,
            purchasedProductState: purchasedProductState,
            storeClientReference: storeClientReference,
            teamStore: teamStore,
            persistenceStores: persistenceStores
        )
    }
}

class AppDelegate: UIResponder, UIApplicationDelegate {

    let widgetAdapter = WidgetAdapter()
    var recordsAppLaunchForReview = true

    func application(_ application: UIApplication, didFinishLaunchingWithOptions launchOptions: [UIApplication.LaunchOptionsKey: Any]?) -> Bool {
        if recordsAppLaunchForReview {
            DispatchQueue.main.async { InAppReviewManager.recordAppLaunch() }
        }

        return true
    }

    override func buildMenu(with builder: UIMenuBuilder) {
        super.buildMenu(with: builder)
        builder.remove(menu: .help)
    }

}

#if DEBUG
/// Explicit dependency composition for previews that construct app-owned views.
///
/// One container owns every reference for the lifetime of a preview hierarchy,
/// while each new preview root receives fresh volatile team storage.
@MainActor
struct PreviewDependencyRoot<Content: View>: View {

    @StateObject private var dependencies = PreviewDependencies()
    private let content: (AppDependencyContext) -> Content

    init(@ViewBuilder content: @escaping () -> Content) {
        self.content = { _ in content() }
    }

    init(@ViewBuilder content: @escaping (AppDependencyContext) -> Content) {
        self.content = content
    }

    var body: some View {
        let context = AppDependencyContext(
            appSettings: dependencies.appSettings,
            purchasedProductState: dependencies.purchasedProductState,
            storeClientReference: dependencies.storeClient,
            teamStore: dependencies.teamStore,
            persistenceStores: nil
        )
        return context.withValues {
            content(context)
                .environment(\.appDependencyContext, context)
        }
    }
}

@MainActor
private final class PreviewDependencies: ObservableObject {
    let appSettings = AppSettings()
    let purchasedProductState = PurchasedProductState()
    let storeClient = StoreClientReference(PreviewStoreClient())
    let teamStore = DefaultTeamStore(storage: VolatileTeamStorage())
}

private final class PreviewStoreClient: StoreClientProtocol {
    @MainActor
    func requestProducts() async throws -> [SKProduct] { [] }
    func purchaseProduct(_ product: SKProduct) { }
    func restorePurchases() { }
}
#endif
