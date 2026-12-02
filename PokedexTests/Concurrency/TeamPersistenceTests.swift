import Combine
import Dependencies
import Foundation
import PokedexCore
import QuartzCore
import SwiftUI
import UIKit
import XCTest
@testable import PikaDex

@MainActor
final class TeamPersistenceTests: XCTestCase {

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
