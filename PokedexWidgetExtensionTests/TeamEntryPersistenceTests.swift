import Dependencies
import Foundation
import Intents
import XCTest

@testable import PokedexCore
@testable import PikaDex

/// Checks widget entries built from isolated, persisted team data.
final class TeamEntryPersistenceTests: XCTestCase {

    #if DEBUG && targetEnvironment(simulator)
    @MainActor
    func testWidgetTestsUseIsolatedApplicationHost() throws {
        let host = try XCTUnwrap(PokedexApp.activeTestHost)
        XCTAssertEqual(host.bundlePath, "PlugIns/PokedexWidgetExtensionTests.xctest")
    }
    #endif

    func testConfiguredEntryLoadsPersistedTeamForSelectedGame() throws {
        let suiteName = "com.danielbyon.pokedex.widget-entry-tests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let selectedTeam = makeTeam(
            name: "Persisted Shield Team",
            identifier: "00000000-0000-0000-0000-000000000121",
            pokemon: "Pikachu"
        )
        let otherGameTeam = makeTeam(
            name: "Sword Team",
            identifier: "00000000-0000-0000-0000-000000000122",
            pokemon: "Eevee"
        )
        let persistedStorage = AppGroupTeamStorage(suiteName: suiteName)
        persistedStorage.saveTeams([selectedTeam], forGame: .shield)
        persistedStorage.saveTeams([otherGameTeam], forGame: .sword)

        let configuration = TeamConfigurationIntent()
        configuration.team = DynamicTeam(identifier: selectedTeam.internalID.uuidString, display: selectedTeam.name)
        configuration.team?.game = Game.shield.rawValue
        let timeline = withDependencies {
            $0.teamStorage = AppGroupTeamStorage(suiteName: suiteName)
        } operation: {
            TeamProvider(loadCurrentGame: { .sword }).makeTimeline(for: configuration)
        }
        let entry = try XCTUnwrap(timeline.entries.first)

        XCTAssertEqual(timeline.entries.count, 1)
        XCTAssertEqual(timeline.policy, .never)
        XCTAssertEqual(entry.teamName, "Persisted Shield Team")
        XCTAssertEqual(entry.teamID, selectedTeam.internalID.uuidString)
        XCTAssertEqual(entry.teamMemberNames, ["Pikachu"])
        XCTAssertEqual(entry.game, Game.shield.rawValue)
        XCTAssertEqual(
            entry.widgetURL?.absoluteString,
            "pikadex://teams/00000000-0000-0000-0000-000000000121?game=shield"
        )
    }

    func testMissingConfigurationUsesCurrentGameTeamAndItsWidgetURL() throws {
        let suiteName = "com.danielbyon.pokedex.widget-entry-tests.\(UUID().uuidString)"
        let defaults = try XCTUnwrap(UserDefaults(suiteName: suiteName))
        defaults.removePersistentDomain(forName: suiteName)
        defer { defaults.removePersistentDomain(forName: suiteName) }

        let currentGameTeam = makeTeam(
            name: "Current Game Team",
            identifier: "00000000-0000-0000-0000-000000000123",
            pokemon: "Eevee"
        )
        AppGroupTeamStorage(suiteName: suiteName).saveTeams([currentGameTeam], forGame: .shield)

        let configuration = TeamConfigurationIntent()
        let timeline = withDependencies {
            $0.teamStorage = AppGroupTeamStorage(suiteName: suiteName)
        } operation: {
            TeamProvider(loadCurrentGame: { .shield }).makeTimeline(for: configuration)
        }
        let entry = try XCTUnwrap(timeline.entries.first)

        XCTAssertEqual(timeline.entries.count, 1)
        XCTAssertEqual(timeline.policy, .never)
        XCTAssertEqual(entry.teamName, "Current Game Team")
        XCTAssertEqual(entry.teamID, currentGameTeam.internalID.uuidString)
        XCTAssertEqual(entry.teamMemberNames, ["Eevee"])
        XCTAssertNil(entry.game)
        XCTAssertEqual(
            entry.widgetURL?.absoluteString,
            "pikadex://teams/00000000-0000-0000-0000-000000000123?game="
        )

        AppGroupTeamStorage(suiteName: suiteName).saveTeams([], forGame: .shield)
        let emptyTimeline = withDependencies {
            $0.teamStorage = AppGroupTeamStorage(suiteName: suiteName)
        } operation: {
            TeamProvider(loadCurrentGame: { .shield }).makeTimeline(for: configuration)
        }
        let emptyEntry = try XCTUnwrap(emptyTimeline.entries.first)

        XCTAssertEqual(emptyTimeline.entries.count, 1)
        XCTAssertEqual(emptyTimeline.policy, .never)
        XCTAssertNil(emptyEntry.teamName)
        XCTAssertNil(emptyEntry.widgetURL)
    }

    private func makeTeam(name: String, identifier: String, pokemon: String) -> Team {
        var member = Team.stub1.members[0]
        member.pokemon = pokemon
        member.formName = pokemon
        return Team(name: name, members: [member], internalID: UUID(uuidString: identifier)!)
    }
}
