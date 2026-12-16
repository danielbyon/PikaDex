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

/// The deadline and writer completion race without either waiting for the main actor.
final class StorageDisposition: @unchecked Sendable {
    enum Outcome: Sendable { case noWriter, noPendingWork, storageReturned, deadline }
    private let lock = NSLock()
    private var winner: Outcome?
    private let terminate: @Sendable (Outcome) -> Void

    init(terminate: @escaping @Sendable (Outcome) -> Void) {
        self.terminate = terminate
    }

    func finish(_ outcome: Outcome) {
        let first = lock.withLock {
            guard winner == nil else { return false }
            winner = outcome
            return true
        }
        if first { terminate(outcome) }
    }
}

/// A blocked app cannot resume editing, even if SwiftUI recreates its scenes.
@MainActor @Observable
final class StorageFailureCoordinator {
    enum Phase { case normal, blocked, settling }
    private(set) var phase = Phase.normal
    #if DEBUG && targetEnvironment(simulator)
    /// Observes the writer after it has competed with the deadline, including when it lost.
    var didAttemptSettlement: (@Sendable () -> Void)?
    #endif
    private var retainedStore: DefaultTeamStore?
    private let disposition: StorageDisposition
    private let schedule: (@escaping @Sendable () -> Void) -> Void
    private static let deadlineQueue = DispatchQueue(label: "com.danielbyon.pokedex.storage-deadline")

    init(
        schedule: ((@escaping @Sendable () -> Void) -> Void)? = nil,
        terminate: @escaping @Sendable (StorageDisposition.Outcome) -> Void
    ) {
        self.schedule = schedule ?? { action in
            Self.deadlineQueue.asyncAfter(deadline: .now() + .seconds(2), execute: action)
        }
        disposition = StorageDisposition(terminate: terminate)
    }

    /// A full disk at startup leaves no session and no team writer to settle.
    func start<Session>(
        open: () throws -> PersistenceStores,
        makeSession: (PersistenceStores) -> Session
    ) throws -> Session? {
        do {
            return makeSession(try open())
        } catch where isInsufficientStorage(error) {
            block(teamStore: nil)
            return nil
        }
    }

    /// Existing scenes can retain a session after a later write failure.
    func activeSession<Session>(_ session: Session?) -> Session? {
        phase == .normal ? session : nil
    }

    func block(teamStore: DefaultTeamStore?) {
        guard phase == .normal else { return }
        teamStore?.closeMutationAdmission()
        retainedStore = teamStore
        phase = .blocked
    }

    func acknowledge() {
        guard phase == .blocked else { return }
        phase = .settling
        guard let retainedStore else {
            disposition.finish(.noWriter)
            return
        }
        schedule { [disposition] in disposition.finish(.deadline) }
        #if DEBUG && targetEnvironment(simulator)
        let didAttemptSettlement = self.didAttemptSettlement
        #endif
        retainedStore.settleAfterAcknowledgment { [disposition] attempted in
            disposition.finish(attempted ? .storageReturned : .noPendingWork)
            #if DEBUG && targetEnvironment(simulator)
            didAttemptSettlement?()
            #endif
        }
    }
}

struct StorageFailureView: View {
    let coordinator: StorageFailureCoordinator

    let title: LocalizedStringKey = "Storage is full"
    let message: LocalizedStringKey = "PikaDex cannot open or save its data. Free up storage, then reopen the app. Pending edits may not be saved."
    let quitTitle: LocalizedStringKey = "Quit PikaDex"

    var isPresented: Binding<Bool> {
        Binding(get: { coordinator.phase == .blocked }, set: { _ in })
    }

    func quit() {
        coordinator.acknowledge()
    }

    var body: some View {
        Text(title)
            .accessibilityIdentifier(coordinator.phase == .blocked ? "storage.blocked" : "storage.acknowledged")
            .alert(title, isPresented: isPresented) {
                Button(quitTitle, action: quit)
            } message: {
                Text(message)
            }
    }
}

#if DEBUG && targetEnvironment(simulator)
/// The host provides a window scene for tests that mount their own views.
/// Each launch owns its stores and never registers a StoreKit queue observer.
@MainActor
final class HostedTestSession {
    let bundlePath: String
    let defaults: UserDefaults
    let settings: AppSettings
    let purchases: PurchasedProductState
    let teams: DefaultTeamStore
    let stores: PersistenceStores
    let client: StoreClient
    private let suite = "PikaDex.HostedTests." + UUID().uuidString

    init(bundlePath: String) throws {
        guard let defaults = UserDefaults(suiteName: suite) else {
            throw AppLaunchProfileError.incompleteAuthorization
        }
        self.bundlePath = bundlePath
        self.defaults = defaults
        settings = AppSettings(userDefaults: defaults)
        purchases = .makeIsolatedForTesting(appGroupDefaults: defaults)
        teams = DefaultTeamStore(storage: VolatileTeamStorage(), notificationCenter: NotificationCenter())
        stores = try PersistenceBootstrap.makeInMemoryForTesting()
        client = .makeIsolatedForTesting(productIdentifiers: PokepediaProduct.allProducts)
    }

    deinit {
        UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
    }
}
#endif

@main
struct PokedexApp: App {

    @Environment(\.scenePhase) private var scenePhase
    @State private var isShowingUpdateMessage = false
    @UIApplicationDelegateAdaptor var appDelegate: AppDelegate
    private let appLaunchProfile: AppLaunchProfile
    private let failure: StorageFailureCoordinator
    private let session: Session?
    #if DEBUG && targetEnvironment(simulator)
    private var testHost: HostedTestSession?
    /// Lets each bundle check the session the app created before XCTest started.
    private(set) static weak var activeTestHost: HostedTestSession?
    #endif

    /// Create services only after every required store has opened successfully.
    @MainActor private struct Session {
        let appSettings: AppSettings
        let purchasedProductState: PurchasedProductState
        let persistenceStores: PersistenceStores
        let teamStore: DefaultTeamStore
        let appDependencyScope: AppDependencyScope
        let storeClientRequestLifetime: StoreClientRequestLifetime
    }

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
        #if DEBUG && targetEnvironment(simulator)
        if case let .hostedXCTest(bundlePath) = appLaunchProfile {
            do {
                let host = try HostedTestSession(bundlePath: bundlePath)
                testHost = host
                Self.activeTestHost = host
            } catch {
                fatalError("Could not initialize the isolated XCTest host: \(error)")
            }
            self.failure = StorageFailureCoordinator { _ in }
            self.session = nil
            return
        }
        #endif

        let isolated = appLaunchProfile.isIsolatedForTesting
        let failure = StorageFailureCoordinator { _ in
            #if DEBUG && targetEnvironment(simulator)
            if isolated { return }
            #endif
            Darwin._exit(EXIT_FAILURE)
        }
        self.failure = failure
        do {
            session = try failure.start {
                #if DEBUG && targetEnvironment(simulator)
                if isolated && ProcessInfo.processInfo.environment["PIKADEX_TEST_STORAGE_FULL"] == "1" {
                    throw CocoaError(.fileWriteOutOfSpace)
                }
                #endif
                return try appLaunchProfile.isIsolatedForTesting
                    ? PersistenceBootstrap.makeBundledCatalogForTesting(
                        userDataDirectoryURL: testProfileDataDirectory
                    )
                    : PersistenceBootstrap.production()
            } makeSession: { persistenceStores in
                let teamStore = DefaultTeamStore(storage: DependencyValues().teamStorage)
                let storeClient = appLaunchProfile.isIsolatedForTesting
                    ? StoreClient.makeIsolatedForTesting(productIdentifiers: PokepediaProduct.allProducts)
                    : StoreClient(productIdentifiers: PokepediaProduct.allProducts)
                return Session(
                    appSettings: AppSettings(userDefaults: appGroupDefaults),
                    purchasedProductState: isolated
                        ? PurchasedProductState.makeIsolatedForTesting(appGroupDefaults: appGroupDefaults)
                        : PurchasedProductState(),
                    persistenceStores: persistenceStores,
                    teamStore: teamStore,
                    appDependencyScope: AppDependencyScope(storeClientReference: StoreClientReference(storeClient)),
                    storeClientRequestLifetime: StoreClientRequestLifetime(coordinator: storeClient.coordinator)
                )
            }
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
        #if DEBUG && targetEnvironment(simulator)
        appDelegate.widgetAdapter = WidgetAdapter()
        #endif
        appDelegate.recordsAppLaunchForReview = session != nil && !isolated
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
            if let session = failure.activeSession(session) {
                session.appDependencyScope.rootView(
                    appSettings: session.appSettings,
                    purchasedProductState: session.purchasedProductState,
                    teamStore: session.teamStore,
                    persistenceStores: session.persistenceStores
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
                        .flushTeamWritesOnBackground(scenePhase: scenePhase, teamStore: session.teamStore)
                }
            } else {
                #if DEBUG && targetEnvironment(simulator)
                if testHost != nil {
                    Color.clear
                } else {
                    StorageFailureView(coordinator: failure)
                }
                #else
                StorageFailureView(coordinator: failure)
                #endif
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

    #if DEBUG && targetEnvironment(simulator)
    var widgetAdapter: WidgetAdapter?
    #else
    let widgetAdapter = WidgetAdapter()
    #endif
    var recordsAppLaunchForReview = false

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
            persistenceStores: dependencies.stores
        )
        return context.withValues {
            content(context)
                .environment(\.appDependencyContext, context)
        }
    }
}

@MainActor
final class PreviewDependencies: ObservableObject {
    let appSettings: AppSettings
    let purchasedProductState: PurchasedProductState
    let storeClient = StoreClientReference(PreviewStoreClient())
    let teamStore = DefaultTeamStore(storage: VolatileTeamStorage(), notificationCenter: NotificationCenter())
    let stores: PersistenceStores
    private let suite = "PikaDex.Preview." + UUID().uuidString

    init() {
        guard let defaults = UserDefaults(suiteName: suite),
              let stores = try? PersistenceBootstrap.makeInMemoryForTesting() else {
            preconditionFailure("Could not create isolated preview stores")
        }
        self.stores = stores
        appSettings = AppSettings(userDefaults: defaults)
        appSettings.currentGame = .sword
        appSettings.shouldUseMetersForHeight = true
        appSettings.shouldUseKilogramsForWeight = true
        purchasedProductState = .makeIsolatedForTesting(appGroupDefaults: defaults)
        purchasedProductState.purchaseState = PokepediaProduct.defaultPurchaseValue
    }

    deinit {
        UserDefaults(suiteName: suite)?.removePersistentDomain(forName: suite)
    }
}

private final class PreviewStoreClient: StoreClientProtocol {
    @MainActor
    func requestProducts() async throws -> [SKProduct] { [] }
    func purchaseProduct(_ product: SKProduct) { }
    func restorePurchases() { }
}
#endif
