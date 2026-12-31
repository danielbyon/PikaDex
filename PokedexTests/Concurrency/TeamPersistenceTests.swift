import Combine
import CoreData
import Dependencies
import Foundation
@testable import PokedexCore
import QuartzCore
import SwiftUI
import UIKit
import XCTest
@testable import PikaDex

@MainActor
final class TeamPersistenceTests: XCTestCase {

    func testStorageFailurePreservesCommittedTeamsOnReopening() async throws {
        let suiteName = "PikaDex.StorageFailure." + UUID().uuidString
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defer { defaults.removePersistentDomain(forName: suiteName) }
        let team = Team(name: "Committed")
        let storage = AppGroupTeamStorage(suiteName: suiteName)
        storage.saveTeams([team], forGame: .sword)
        let store = DefaultTeamStore(storage: storage, notificationCenter: NotificationCenter())
        let probe = TerminationProbe()
        let coordinator = StorageFailureCoordinator(terminate: probe.record)
        coordinator.block(teamStore: store)
        store.removeTeam(team, forGame: .sword)
        store.saveTeam(Team(name: "Rejected"), forGame: .sword)
        coordinator.acknowledge()
        await fulfillment(of: [probe.called], timeout: 2)
        XCTAssertEqual(probe.outcomes, [.noPendingWork])
        XCTAssertEqual(store[.sword], [team])
        let reopened = DefaultTeamStore(storage: AppGroupTeamStorage(suiteName: suiteName))
        XCTAssertEqual(reopened[.sword], [team])
    }

    func testWrappedStorageFailureClassification() {
        let inner = NSError(domain: NSPOSIXErrorDomain, code: Int(ENOSPC))
        let error = PersistenceBootstrapError(
            stage: .validatingNativeCatalog,
            modelName: "PokemonReference",
            recoveryContext: .preserveStoreForDiagnosis,
            underlyingError: NativeCatalogError.openFailed(underlying: inner)
        )
        XCTAssertTrue(isInsufficientStorage(error))
        XCTAssertTrue(isInsufficientStorage(NSError(
            domain: NSCocoaErrorDomain, code: 1,
            userInfo: [NSMultipleUnderlyingErrorsKey: [CocoaError(.fileReadNoPermission) as NSError, inner]]
        )))
        XCTAssertFalse(isInsufficientStorage(NSError(domain: NSPOSIXErrorDomain, code: Int(EIO))))
        XCTAssertFalse(isInsufficientStorage(NSError(domain: NSSQLiteErrorDomain, code: 11)))
    }

    func testStorageClassificationRequiresStructuredEvidence() {
        let full = NSError(domain: NSPOSIXErrorDomain, code: Int(ENOSPC))
        XCTAssertTrue(isInsufficientStorage(NativeCatalogError.openFailed(underlying: full)))
        XCTAssertTrue(isInsufficientStorage(CocoaError(.fileWriteOutOfSpace)))
        XCTAssertTrue(isInsufficientStorage(NSError(domain: NSSQLiteErrorDomain, code: 13 | (1 << 8))))
        XCTAssertTrue(isInsufficientStorage(NSError(domain: NSCocoaErrorDomain, code: 1,
                                                    userInfo: [NSUnderlyingErrorKey: full])))
        XCTAssertFalse(isInsufficientStorage(NSError(domain: NSSQLiteErrorDomain, code: 10 | (19 << 8))))
        XCTAssertFalse(isInsufficientStorage(CocoaError(.fileReadNoPermission)))
        XCTAssertFalse(isInsufficientStorage(NativeCatalogError.validation("SQLITE_FULL: no space left")))
    }

    func testStorageOpenFailureSuppressesSessionUntilFreshStartup() throws {
        let probe = TerminationProbe()
        let failure = StorageFailureCoordinator(schedule: { _ in XCTFail("No writer to settle") },
                                                terminate: probe.record)
        let failed = try failure.start {
            throw CocoaError(.fileWriteOutOfSpace)
        } makeSession: { stores in
            XCTFail("Startup must not create services after a failed open")
            return stores
        }
        XCTAssertNil(failed)
        XCTAssertNil(failure.activeSession(failed))
        XCTAssertEqual(failure.phase, .blocked)
        let alert = StorageFailureView(coordinator: failure)
        XCTAssertEqual(alert.title, "Storage is full")
        XCTAssertEqual(alert.message, "PikaDex cannot open or save its data. Free up storage, then reopen the app. Pending edits may not be saved.")
        XCTAssertEqual(alert.quitTitle, "Quit PikaDex")
        XCTAssertTrue(alert.isPresented.wrappedValue)
        alert.isPresented.wrappedValue = false
        XCTAssertTrue(alert.isPresented.wrappedValue)
        XCTAssertTrue(probe.outcomes.isEmpty)
        alert.quit()
        alert.quit()
        XCTAssertFalse(alert.isPresented.wrappedValue)
        XCTAssertEqual(failure.phase, .settling)
        XCTAssertEqual(probe.outcomes, [.noWriter])

        let fresh = StorageFailureCoordinator(terminate: { _ in XCTFail("Unexpected termination") })
        let reopened = try fresh.start {
            try PersistenceBootstrap.makeInMemoryForTesting()
        } makeSession: { $0 }
        XCTAssertNotNil(fresh.activeSession(reopened))
        XCTAssertFalse(StorageFailureView(coordinator: fresh).isPresented.wrappedValue)
        XCTAssertNil(failure.activeSession(reopened))
    }

    func testOtherOpenErrorsPropagateWithoutStorageWarning() {
        let failure = StorageFailureCoordinator(terminate: { _ in XCTFail("Unexpected termination") })
        XCTAssertThrowsError(try failure.start {
            throw CocoaError(.fileReadNoPermission)
        } makeSession: { $0 }) { error in
            XCTAssertEqual((error as? CocoaError)?.code, .fileReadNoPermission)
        }
        XCTAssertEqual(failure.phase, .normal)
    }

    func testStorageFailureWithoutWriterTerminatesOnlyAfterAcknowledgment() {
        let probe = TerminationProbe()
        let coordinator = StorageFailureCoordinator(schedule: { _ in XCTFail("No writer to settle") },
                                                    terminate: probe.record)
        coordinator.block(teamStore: nil)
        XCTAssertEqual(coordinator.phase, .blocked)
        XCTAssertEqual(probe.outcomes, [])
        coordinator.acknowledge()
        coordinator.acknowledge()
        XCTAssertEqual(probe.outcomes, [.noWriter])
    }

    func testSettlementWithoutAPendingEditDoesNotWrite() async throws {
        let probe = TerminationProbe()
        var expire: (@Sendable () -> Void)?
        let storage = RecordingTeamStorage()
        let coordinator = StorageFailureCoordinator(schedule: { expire = $0 }, terminate: probe.record)
        coordinator.block(teamStore: DefaultTeamStore(storage: storage))
        coordinator.acknowledge()
        await fulfillment(of: [probe.called], timeout: 2)
        XCTAssertEqual(storage.saveCount, 0)
        XCTAssertEqual(probe.outcomes, [.noPendingWork])
        let deadline = try XCTUnwrap(expire)
        deadline()
        XCTAssertEqual(probe.outcomes, [.noPendingWork])
    }

    func testSettlementConsumesOnlyLatestPendingSnapshot() async {
        let probe = TerminationProbe()
        var expire: (@Sendable () -> Void)?
        let coordinator = StorageFailureCoordinator(schedule: { expire = $0 }, terminate: probe.record)
        let storage = RecordingTeamStorage()
        let store = DefaultTeamStore(storage: storage, debounceInterval: 3600)
        let team = Team(name: "Latest")
        store.setTeams([Team(name: "Superseded")], forGame: .sword)
        store.setTeams([team], forGame: .sword)
        coordinator.block(teamStore: store)
        store.setTeams([], forGame: .sword)
        flushPendingTeamWrites(for: .background, teamStore: store)
        XCTAssertEqual(store[.sword], [team])
        XCTAssertEqual(storage.saveCount, 0)
        coordinator.acknowledge()
        await fulfillment(of: [probe.called], timeout: 2)
        expire?()
        XCTAssertEqual(probe.outcomes, [.storageReturned])
        XCTAssertEqual(storage.saveCount, 1)
        XCTAssertEqual(storage.savedTeams(for: .sword), [team])
    }

    func testTerminalDeadlineDoesNotJoinBlockedWriter() async throws {
        try await checkBlockedWriter(useProductionClock: false)
    }

    func testProductionDeadlineIsIndependentOfBlockedWriter() async throws {
        try await checkBlockedWriter(useProductionClock: true)
    }

    private func checkBlockedWriter(useProductionClock: Bool) async throws {
        let probe = TerminationProbe()
        var expire: (@Sendable () -> Void)?
        let coordinator = useProductionClock
            ? StorageFailureCoordinator(terminate: probe.record)
            : StorageFailureCoordinator(schedule: { expire = $0 }, terminate: probe.record)
        let storage = BlockedTeamStorage()
        let store = DefaultTeamStore(storage: storage, notificationCenter: NotificationCenter(),
                                     debounceInterval: 0)
        let defaults = IsolatedUserDefaults()
        let purchases = PurchasedProductStateTestHarness()
        defer { defaults.cleanUp(); purchases.cleanUp() }
        let settings = AppSettings(userDefaults: defaults.defaults)
        settings.currentGame = .sword
        let stores = try PersistenceBootstrap.makeBundledCatalogForTesting()
        let scope = AppDependencyScope(storeClientReference: StoreClientReference(TestStoreClient()))
        let mounted = expectation(description: "Interactive content appeared")
        let removed = expectation(description: "Interactive content disappeared")
        let blocked = expectation(description: "Blocking surface appeared")
        let settled = expectation(description: "Writer finished its disposition attempt")
        settled.assertForOverFulfill = true
        coordinator.didAttemptSettlement = { settled.fulfill() }
        let content = scope.rootView(appSettings: settings, purchasedProductState: purchases.state,
                                     teamStore: store, persistenceStores: stores) {
            ContentView(isTestProfileActive: true)
                .onAppear { mounted.fulfill() }
                .onDisappear { removed.fulfill() }
        }
        let root = MountedStorageFailure(coordinator: coordinator, content: content, blocked: blocked)
        let host = try HostedContentView(rootView: root, size: CGSize(width: 390, height: 844))
        defer { host.remove() }
        await fulfillment(of: [mounted], timeout: 2)
        let team = Team(name: "In flight")
        store.setTeams([team], forGame: .sword)
        await fulfillment(of: [storage.entered], timeout: 2)
        coordinator.block(teamStore: store)
        store.setTeams([], forGame: .sword)
        flushPendingTeamWrites(for: .background, teamStore: store)
        XCTAssertEqual(store[.sword], [team])
        await fulfillment(of: [removed, blocked], timeout: 2)
        XCTAssertEqual(coordinator.phase, .blocked)
        XCTAssertFalse(storage.returned)
        XCTAssertTrue(probe.outcomes.isEmpty)
        // The isolated UI journey taps Quit PikaDex. Here the same action races a blocked writer.
        coordinator.acknowledge()
        coordinator.acknowledge()
        expire?()
        await fulfillment(of: [probe.called], timeout: 4)
        XCTAssertEqual(probe.outcomes, [.deadline])
        XCTAssertEqual(storage.returned, false)
        XCTAssertEqual(storage.count, 1)
        storage.release.signal()
        await fulfillment(of: [storage.finished, settled], timeout: 2)
        coordinator.acknowledge()
        expire?()
        XCTAssertEqual(probe.outcomes, [.deadline])
        XCTAssertEqual(storage.count, 1)
    }

    func testAutomaticTeamEditsPreserveLatestTeamAndMemberValues() async throws {
        let fixture = makeSavedTeam()
        let first = try XCTUnwrap(fixture.model.members.first)
        let second = try XCTUnwrap(fixture.model.members.last)

        first.level = 42
        fixture.model.name.wrappedValue = "Renamed"
        second.level = 73
        await drainMainQueue()

        var expected = fixture.team
        expected.name = "Renamed"
        expected.members[0].level = 42
        expected.members[1].level = 73
        let saved = fixture.store.getTeams(forGame: .sword)
        XCTAssertEqual(saved.map(\.internalID), [expected.internalID, fixture.otherTeam.internalID])
        XCTAssertEqual(saved.first?.name, expected.name, "The member edit must preserve the renamed team")
        XCTAssertEqual(saved.first?.members.map(\.level), expected.members.map(\.level))
        XCTAssertEqual(saved.first?.members.map(\.internalID), expected.members.map(\.internalID))
        XCTAssertEqual(saved, [expected, fixture.otherTeam])
        XCTAssertEqual(fixture.store.getTeams(forGame: .shield), [])
    }

    func testRetainedMemberEditsPreserveFieldsSavedByRecreatedModel() async throws {
        let fixture = makeSavedTeam()
        let list = withDependencies {
            $0.teamStore = fixture.store
        } operation: {
            TeamListViewModel()
        }
        let retained = try XCTUnwrap(fixture.model.members.first)
        let route = Route.content(.teamMember(
            game: .sword,
            teamID: fixture.team.internalID,
            memberID: retained.teamMember.internalID,
            viewModel: retained
        ))
        fixture.model.name.wrappedValue = "Renamed"
        let listRefreshed = expectation(description: "The list rebuilt the renamed team")
        let observation = list.$sections
            .map { $0.flatMap(\.teams) }
            .first { $0.contains { $0.team.internalID == fixture.team.internalID && $0.team.name == "Renamed" } }
            .sink { _ in listRefreshed.fulfill() }
        defer { observation.cancel() }
        await fulfillment(of: [listRefreshed], timeout: 2)

        let recreated = try XCTUnwrap(list.sections.flatMap(\.teams)
            .first { $0.team.internalID == fixture.team.internalID }?.members.first)
        XCTAssertFalse(retained === recreated)
        XCTAssertEqual(retained.teamMember.internalID, recreated.teamMember.internalID)
        guard case let .content(.teamMember(_, _, _, original)) = route else {
            return XCTFail("Expected the retained member route")
        }
        XCTAssertTrue(original === retained)

        recreated.level = 42
        recreated.binding(for: \.hp.ev).wrappedValue = 24
        retained.binding(for: \.nickname).wrappedValue = "Edited"
        retained.binding(for: \.hp.iv).wrappedValue = 12
        await drainMainQueue()

        var expected = fixture.team
        expected.name = "Renamed"
        expected.members[0].level = 42
        expected.members[0].hp.ev = 24
        expected.members[0].nickname = "Edited"
        expected.members[0].hp.iv = 12
        let saved = fixture.store.getTeams(forGame: .sword)
        let edited = saved.first?.members.first
        XCTAssertEqual(edited?.level, 42, "The retained nickname edit must preserve the recreated model's level")
        XCTAssertEqual(edited?.hp.ev, 24, "The retained IV edit must preserve the recreated model's EV")
        XCTAssertEqual(edited?.hp.iv, 12)
        XCTAssertEqual(edited?.nickname, "Edited")
        XCTAssertEqual(saved, [expected, fixture.otherTeam])
    }

    func testRetainedEditorsCannotRestoreDeletedTeamsOrMembers() async throws {
        let fixture = makeSavedTeam()
        let removed = try XCTUnwrap(fixture.model.members.first)
        let other = try XCTUnwrap(fixture.model.members.last)
        var publications = 0
        let observation = fixture.store.teams.dropFirst().sink { _ in publications += 1 }
        defer { observation.cancel() }

        fixture.model.removeMember(removed.teamMember)
        fixture.store.flushPendingWrites()
        let writesAfterMemberDeletion = fixture.storage.saveCount
        let publicationsAfterMemberDeletion = publications
        removed.level = 42
        await drainMainQueue()
        fixture.store.flushPendingWrites()
        XCTAssertEqual(fixture.store.getTeams(forGame: .sword).first?.members, [other.teamMember])
        XCTAssertEqual(publications, publicationsAfterMemberDeletion)
        XCTAssertEqual(fixture.storage.saveCount, writesAfterMemberDeletion)

        fixture.store.removeTeam(fixture.team, forGame: .sword)
        fixture.store.flushPendingWrites()
        let writesAfterTeamDeletion = fixture.storage.saveCount
        let publicationsAfterTeamDeletion = publications
        fixture.model.name.wrappedValue = "Deleted team"
        fixture.model.addMember(.charizard)
        fixture.model.removeMember(other.teamMember)
        other.level = 73
        await drainMainQueue()
        fixture.store.flushPendingWrites()
        XCTAssertEqual(fixture.store.getTeams(forGame: .sword), [fixture.otherTeam])
        XCTAssertEqual(publications, publicationsAfterTeamDeletion)
        XCTAssertEqual(fixture.storage.saveCount, writesAfterTeamDeletion)
    }

    func testRetainedTeamCannotAddASeventhMember() throws {
        let fixture = makeSavedTeam(memberCount: 5)
        let addFromPicker = fixture.model.addMember
        let refreshed = withDependencies {
            $0.teamStore = fixture.store
        } operation: {
            TeamViewModel(team: fixture.team, game: .sword)
        }

        refreshed.addMember(.charizard)
        let six = try XCTUnwrap(fixture.store.getTeams(forGame: .sword).first)
        XCTAssertEqual(six.members.count, 6)
        fixture.store.flushPendingWrites()
        let savedBeforeRejectedAdd = fixture.storage.saveCount
        var publications = 0
        let observation = fixture.store.teams.dropFirst().sink { _ in publications += 1 }
        defer { observation.cancel() }

        addFromPicker(.charizard)
        fixture.store.flushPendingWrites()
        XCTAssertEqual(fixture.store.getTeams(forGame: .sword), [six, fixture.otherTeam])
        XCTAssertEqual(publications, 0)
        XCTAssertEqual(fixture.storage.saveCount, savedBeforeRejectedAdd)

        refreshed.removeMember(try XCTUnwrap(six.members.last))
        addFromPicker(.charizard)
        let updated = try XCTUnwrap(fixture.store.getTeams(forGame: .sword).first)
        XCTAssertEqual(updated.members.count, 6)
        XCTAssertEqual(Set(updated.members.map(\.internalID)).count, 6)
    }

    func testImmediateBackgroundFlushPersistsMemberEdit() throws {
        let fixture = makeSavedTeam()
        let member = try XCTUnwrap(fixture.model.members.first)

        member.binding(for: \.nickname).wrappedValue = "Immediate"
        member.level = 42
        XCTAssertEqual(fixture.storage.saveCount, 0)
        flushPendingTeamWrites(for: .background, teamStore: fixture.store)

        XCTAssertEqual(fixture.storage.savedTeams(for: .sword)?.first?.members.first?.level, 42)
        XCTAssertEqual(fixture.storage.savedTeams(for: .sword)?.first?.members.first?.nickname, "Immediate")
        XCTAssertEqual(fixture.storage.saveCount, 1)
    }

    func testDebouncedTeamSnapshotPersistsAndNotifies() async {
        let storage = RecordingTeamStorage()
        let center = NotificationCenter()
        let store = DefaultTeamStore(storage: storage, notificationCenter: center, debounceInterval: 0)
        let committed = expectation(description: "The writer committed the debounced snapshot")
        let notifications = TeamWriteNotifications()
        let observer = center.addObserver(forName: .teamsUpdated, object: nil, queue: nil) { _ in
            if notifications.record(writeCount: storage.saveCount) == 1 {
                committed.fulfill()
            }
        }
        defer { center.removeObserver(observer) }

        let team = Team(name: "Debounced")
        store.setTeams([team], forGame: .sword)
        await fulfillment(of: [committed], timeout: 5)
        store.flushPendingWrites()

        XCTAssertEqual(storage.savedTeams(for: .sword), [team])
        XCTAssertEqual(storage.saveCount, 1)
        XCTAssertEqual(notifications.writeCounts, [1])
    }

    func testSceneBackgroundFlushesPendingTeamWritesAndReloads() async throws {
        let storage = RecordingTeamStorage()
        let center = NotificationCenter()
        let store = DefaultTeamStore(storage: storage, notificationCenter: center, debounceInterval: 3_600)
        let notifications = TeamWriteNotifications()
        let observer = center.addObserver(forName: .teamsUpdated, object: nil, queue: nil) { _ in
            notifications.record(writeCount: storage.saveCount)
        }
        defer { center.removeObserver(observer) }

        let driver = TestScenePhase()
        defer { driver.cancelAdvance() }
        var phaseAcknowledgement = expectation(description: "The lifecycle view appeared")
        let lifecycleView = TeamPersistenceLifecycleView(driver: driver, teamStore: store) {
            let acknowledgement = phaseAcknowledgement
            DispatchQueue.main.async { acknowledgement.fulfill() }
        }
        let scene = try XCTUnwrap(UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }.first)
        let window = UIWindow(windowScene: scene)
        window.rootViewController = UIHostingController(rootView: lifecycleView)
        window.makeKeyAndVisible()
        defer { window.isHidden = true }
        await fulfillment(of: [phaseAcknowledgement], timeout: 5)

        let member = makeTeamMember(form: .charizard, id: UUID(), nickname: "Committed", level: 42)
        let team = Team(name: "Latest", members: [member])
        store.setTeams([team], forGame: .sword)
        phaseAcknowledgement = expectation(description: "The inactive phase was delivered")
        driver.advance(to: .inactive)
        await fulfillment(of: [phaseAcknowledgement], timeout: 5)
        XCTAssertNil(storage.savedTeams(for: .sword))
        XCTAssertEqual(storage.saveCount, 0)
        XCTAssertEqual(notifications.writeCounts, [])

        phaseAcknowledgement = expectation(description: "The background phase was delivered")
        driver.advance(to: .background)
        await fulfillment(of: [phaseAcknowledgement], timeout: 5)
        XCTAssertEqual(storage.saveCount, 1)
        XCTAssertEqual(notifications.writeCounts, [1])
        let reloaded = DefaultTeamStore(storage: storage)
        XCTAssertEqual(reloaded.getTeams(forGame: .sword), [team])

        phaseAcknowledgement = expectation(description: "The active phase was delivered")
        driver.advance(to: .active)
        await fulfillment(of: [phaseAcknowledgement], timeout: 5)
        phaseAcknowledgement = expectation(description: "The second background phase was delivered")
        driver.advance(to: .background)
        await fulfillment(of: [phaseAcknowledgement], timeout: 5)
        XCTAssertEqual(storage.saveCount, 1)
        XCTAssertEqual(notifications.writeCounts, [1])
    }

    private func makeSavedTeam(memberCount: Int = 2) -> (
        team: Team, otherTeam: Team, store: DefaultTeamStore,
        storage: RecordingTeamStorage, model: TeamViewModel
    ) {
        let members = (1...memberCount).map { position in
            makeTeamMember(
                form: .charizard,
                id: UUID(uuidString: String(format: "6622B4E5-DAF2-4993-8440-%012d", position))!,
                nickname: "Member \(position)",
                level: 12
            )
        }
        let team = Team(
            name: "Original",
            members: members,
            internalID: UUID(uuidString: "6622B4E5-DAF2-4993-8440-000000000101")!
        )
        let otherTeam = Team(
            name: "Unrelated",
            internalID: UUID(uuidString: "6622B4E5-DAF2-4993-8440-000000000102")!
        )
        let storage = RecordingTeamStorage(teamsByGame: [.sword: [team, otherTeam]])
        let store = DefaultTeamStore(storage: storage, notificationCenter: NotificationCenter(), debounceInterval: 3_600)
        let model = withDependencies {
            $0.teamStore = store
        } operation: {
            TeamViewModel(team: team, game: .sword)
        }
        return (team, otherTeam, store, storage, model)
    }

    private func drainMainQueue() async {
        let drained = expectation(description: "Pending main-queue deliveries completed")
        DispatchQueue.main.async { drained.fulfill() }
        await fulfillment(of: [drained], timeout: 2)
    }
}

@MainActor
private final class TestScenePhase: NSObject, ObservableObject {
    @Published private(set) var phase: ScenePhase = .active

    private var nextPhase: ScenePhase?
    private var displayLink: CADisplayLink?

    func advance(to phase: ScenePhase) {
        nextPhase = phase
        let link = CADisplayLink(target: self, selector: #selector(updatePhase))
        displayLink = link
        link.add(to: .main, forMode: .common)
    }

    func cancelAdvance() {
        displayLink?.invalidate()
        displayLink = nil
        nextPhase = nil
    }

    @objc private func updatePhase() {
        guard let nextPhase else { return }
        cancelAdvance()
        phase = nextPhase
    }
}

@MainActor
private struct TeamPersistenceLifecycleView: View {
    @ObservedObject var driver: TestScenePhase
    let teamStore: DefaultTeamStore
    let acknowledgePhase: () -> Void

    var body: some View {
        Color.clear
            .flushTeamWritesOnBackground(scenePhase: driver.phase, teamStore: teamStore)
            .onChange(of: driver.phase, initial: true) { _, _ in
                acknowledgePhase()
            }
    }
}

/// Mount both production branches so disappearance is observed independently of store retention.
@MainActor
private struct MountedStorageFailure<Content: View>: View {
    let coordinator: StorageFailureCoordinator
    let content: Content
    let blocked: XCTestExpectation

    var body: some View {
        if let content = coordinator.activeSession(content) {
            content
        } else {
            StorageFailureView(coordinator: coordinator)
                .onAppear { blocked.fulfill() }
        }
    }
}

private final class TerminationProbe: @unchecked Sendable {
    let called = XCTestExpectation(description: "Termination requested")
    private let lock = NSLock()
    private var recorded: [StorageDisposition.Outcome] = []
    var outcomes: [StorageDisposition.Outcome] { lock.withLock { recorded } }

    func record(_ outcome: StorageDisposition.Outcome) {
        lock.withLock { recorded.append(outcome) }
        called.fulfill()
    }
}

private final class BlockedTeamStorage: TeamStorage, @unchecked Sendable {
    let entered = XCTestExpectation(description: "Storage call entered")
    let finished = XCTestExpectation(description: "Storage call returned")
    let release = DispatchSemaphore(value: 0)
    private let lock = NSLock()
    private var calls = 0
    private var didReturn = false
    var count: Int { lock.withLock { calls } }
    var returned: Bool { lock.withLock { didReturn } }

    func loadTeams(forGame game: Game) -> [Team]? { nil }

    func saveTeams(_ teams: [Team], forGame game: Game) {
        let first = lock.withLock { calls += 1; return calls == 1 }
        guard first else { return }
        entered.fulfill()
        release.wait()
        lock.withLock { didReturn = true }
        finished.fulfill()
    }
}
