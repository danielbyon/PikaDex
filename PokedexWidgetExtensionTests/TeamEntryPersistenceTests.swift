import Foundation
import XCTest

@testable import PokedexCore

/// Checks widget entries built from isolated, persisted team data.
final class TeamEntryPersistenceTests: XCTestCase {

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
        AppGroupTeamStorage(suiteName: suiteName).saveTeams([selectedTeam], forGame: .shield)
        AppGroupTeamStorage(suiteName: suiteName).saveTeams([otherGameTeam], forGame: .sword)

        let timeline = TeamEntryResolver(
            storage: AppGroupTeamStorage(suiteName: suiteName),
            loadCurrentGame: { .sword }
        ).timeline(
            gameRawValue: Game.shield.rawValue,
            teamIdentifier: selectedTeam.internalID.uuidString,
            date: fixedDate
        )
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

        let resolver = TeamEntryResolver(
            storage: AppGroupTeamStorage(suiteName: suiteName),
            loadCurrentGame: { .shield }
        )
        let timeline = resolver.timeline(gameRawValue: nil, teamIdentifier: nil, date: fixedDate)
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
        let emptyTimeline = resolver.timeline(gameRawValue: nil, teamIdentifier: nil, date: fixedDate)
        let emptyEntry = try XCTUnwrap(emptyTimeline.entries.first)

        XCTAssertEqual(emptyTimeline.entries.count, 1)
        XCTAssertEqual(emptyTimeline.policy, .never)
        XCTAssertNil(emptyEntry.teamName)
        XCTAssertNil(emptyEntry.widgetURL)
    }

    private var fixedDate: Date { Date(timeIntervalSince1970: 456) }

    private func makeTeam(name: String, identifier: String, pokemon: String) -> Team {
        var member = Team.stub1.members[0]
        member.pokemon = pokemon
        member.formName = pokemon
        return Team(name: name, members: [member], internalID: UUID(uuidString: identifier)!)
    }
}
