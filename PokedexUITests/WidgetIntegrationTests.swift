import XCTest

final class WidgetIntegrationTests: XCTestCase {

    override func setUp() {
        super.setUp()
        continueAfterFailure = false
    }

    func testWidgetRendersSelectedTeamAndOpensTeamsSection() throws {
        try requireDisposableSimulator()
        try requireAuthorizedTestProfile()

        let springboard = XCUIApplication(bundleIdentifier: "com.apple.springboard")
        XCUIDevice.shared.press(.home)
        let homeScreen = springboard.windows.firstMatch
        XCTAssertTrue(homeScreen.waitForExistence(timeout: 10), springboard.debugDescription)
        assertNoExistingWidgets(in: springboard)

        let app = XCUIApplication()
        app.launchEnvironment = try applicationEnvironment(includeInitializationToken: true)
        app.launch()
        assertTestProfileActive(in: app)

        let doneButton = app.buttons["Done"]
        if doneButton.waitForExistence(timeout: 3) {
            doneButton.tap()
        }

        let notNowButton = app.buttons["Not Now"]
        if notNowButton.waitForExistence(timeout: 3) {
            notNowButton.tap()
        }

        let fixtureID = String(UUID().uuidString.prefix(8))
        let baselineTeamName = "Widget Baseline \(fixtureID)"
        let selectedTeamName = "Widget Selected \(fixtureID)"
        createTeam(named: baselineTeamName, containing: "Pikachu", in: app)
        createTeam(named: selectedTeamName, containing: "Eevee", in: app)
        XCTAssertTrue(app.staticTexts[baselineTeamName].exists, app.debugDescription)
        XCTAssertTrue(app.staticTexts[selectedTeamName].exists, app.debugDescription)

        let homeButton = app.buttons["Home"]
        XCTAssertTrue(homeButton.waitForExistence(timeout: 10), app.debugDescription)
        homeButton.tap()
        XCTAssertTrue(app.buttons["Pokémon"].waitForExistence(timeout: 10), app.debugDescription)
        XCUIDevice.shared.press(.home)
        XCTAssertTrue(app.wait(for: .runningBackground, timeout: 10), app.debugDescription)
        XCTAssertTrue(homeScreen.waitForExistence(timeout: 10), springboard.debugDescription)

        app.terminate()
        app.launchEnvironment = try applicationEnvironment(includeInitializationToken: false)
        app.launch()
        assertTestProfileActive(in: app)
        let postRelaunchDoneButton = app.buttons["Done"]
        if postRelaunchDoneButton.waitForExistence(timeout: 3) {
            postRelaunchDoneButton.tap()
        }
        let postRelaunchNotNowButton = app.buttons["Not Now"]
        if postRelaunchNotNowButton.waitForExistence(timeout: 3) {
            postRelaunchNotNowButton.tap()
        }
        let teamsButton = app.buttons["Teams"]
        XCTAssertTrue(teamsButton.waitForExistence(timeout: 10), app.debugDescription)
        teamsButton.tap()
        XCTAssertTrue(app.navigationBars["Teams"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts[baselineTeamName].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts[selectedTeamName].waitForExistence(timeout: 10), app.debugDescription)
        app.staticTexts[selectedTeamName].tap()
        XCTAssertTrue(app.staticTexts["Eevee"].waitForExistence(timeout: 10), app.debugDescription)

        let reopenedHomeButton = app.buttons["Home"]
        XCTAssertTrue(reopenedHomeButton.waitForExistence(timeout: 10), app.debugDescription)
        reopenedHomeButton.tap()
        XCTAssertTrue(app.buttons["Pokémon"].waitForExistence(timeout: 10), app.debugDescription)
        XCUIDevice.shared.press(.home)
        XCTAssertTrue(app.wait(for: .runningBackground, timeout: 10), app.debugDescription)
        XCTAssertTrue(homeScreen.waitForExistence(timeout: 10), springboard.debugDescription)

        app.terminate()
        let widget = addWidget(on: homeScreen, springboard: springboard)
        XCTAssertTrue(springboard.staticTexts[baselineTeamName].waitForExistence(timeout: 15), springboard.debugDescription)
        let selectedTeam = configure(widget, toShow: selectedTeamName, in: springboard)
        XCTAssertTrue(
            springboard.staticTexts["Eevee"].waitForExistence(timeout: 10),
            springboard.debugDescription
        )
        selectedTeam.tap()

        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 15), app.debugDescription)
        XCTAssertTrue(app.navigationBars["Teams"].waitForExistence(timeout: 10), app.debugDescription)
        assertTestProfileActive(in: app)
        XCTAssertTrue(app.staticTexts[baselineTeamName].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts[selectedTeamName].waitForExistence(timeout: 10), app.debugDescription)
        app.staticTexts[selectedTeamName].tap()
        XCTAssertTrue(app.staticTexts["Eevee"].exists, app.debugDescription)
    }

    private func requireDisposableSimulator() throws {
        let environment = ProcessInfo.processInfo.environment
        let simulatorName = environment["SIMULATOR_DEVICE_NAME"] ?? ""
        let expectedSimulatorName = environment["PIKADEX_WIDGET_TEST_SIMULATOR_NAME"]
        let simulatorID = environment["SIMULATOR_UDID"]
        let expectedSimulatorID = environment["PIKADEX_WIDGET_TEST_SIMULATOR_UDID"]
        guard simulatorName.hasPrefix("PikaDex Widget Integration Disposable "),
              simulatorName == expectedSimulatorName,
              let simulatorID,
              simulatorID == expectedSimulatorID,
              UUID(uuidString: simulatorID) != nil else {
            throw XCTSkip(
                "Widget integration requires the exact disposable simulator name and ID "
                    + "provided to the test launch."
            )
        }
    }

    private func requireAuthorizedTestProfile() throws {
        let environment = ProcessInfo.processInfo.environment
        guard environment["PIKADEX_TEST_PROFILE"] == "isolated",
              let token = environment["PIKADEX_TEST_PROFILE_TOKEN"],
              UUID(uuidString: token) != nil,
              environment["PIKADEX_TEST_SIMULATOR_UDID"] == environment["SIMULATOR_UDID"],
              environment["PIKADEX_TEST_SIMULATOR_NAME"] == environment["SIMULATOR_DEVICE_NAME"] else {
            XCTFail("The widget test did not receive a complete isolated profile authorization.")
            throw TestEnvironmentError.missingProfileAuthorization
        }
    }

    private func applicationEnvironment(includeInitializationToken: Bool) throws -> [String: String] {
        let environment = ProcessInfo.processInfo.environment
        guard let simulatorIdentifier = environment["SIMULATOR_UDID"],
              let simulatorName = environment["SIMULATOR_DEVICE_NAME"],
              simulatorIdentifier == environment["PIKADEX_TEST_SIMULATOR_UDID"],
              simulatorName == environment["PIKADEX_TEST_SIMULATOR_NAME"] else {
            XCTFail("The widget test is missing its disposable simulator identity.")
            throw TestEnvironmentError.missingProfileAuthorization
        }

        var appEnvironment = [
            "PIKADEX_TEST_PROFILE": "isolated",
            "PIKADEX_TEST_SIMULATOR_UDID": simulatorIdentifier,
            "PIKADEX_TEST_SIMULATOR_NAME": simulatorName,
            "SIMULATOR_UDID": simulatorIdentifier,
            "SIMULATOR_DEVICE_NAME": simulatorName
        ]
        guard let token = environment["PIKADEX_TEST_PROFILE_TOKEN"],
              UUID(uuidString: token) != nil else {
            XCTFail("The widget test is missing its initialization token.")
            throw TestEnvironmentError.missingProfileAuthorization
        }
        appEnvironment["PIKADEX_TEST_PROFILE_TOKEN"] = token
        if includeInitializationToken {
            appEnvironment["PIKADEX_TEST_RESET_TOKEN"] = UUID().uuidString
        }
        return appEnvironment
    }

    private func assertTestProfileActive(in app: XCUIApplication) {
        let marker = app.staticTexts["pokedex.appLaunchProfile.active"].firstMatch
        XCTAssertTrue(marker.waitForExistence(timeout: 15), app.debugDescription)
    }

    private func assertNoExistingWidgets(in springboard: XCUIApplication) {
        let widgets = springboard.icons.matching(
            NSPredicate(format: "identifier == %@ AND value == %@", "PikaDex", "Widget")
        )
        XCTAssertFalse(
            widgets.firstMatch.exists,
            "The disposable simulator already has a PikaDex widget; create a fresh simulator.\n"
                + springboard.debugDescription
        )
    }

    private func addWidget(
        on homeScreen: XCUIElement,
        springboard: XCUIApplication
    ) -> XCUIElement {
        let existingDoneButton = springboard.buttons["Done"]
        if existingDoneButton.waitForExistence(timeout: 1) {
            existingDoneButton.tap()
        }

        homeScreen.coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.35))
            .press(forDuration: 1.5)

        let editHomeScreen = springboard.buttons["Edit Home Screen"]
        if editHomeScreen.waitForExistence(timeout: 3) {
            editHomeScreen.tap()
        } else {
            let editButton = springboard.buttons["Edit"]
            if editButton.waitForExistence(timeout: 3) {
                editButton.tap()
            }
        }

        let addWidgetButton = springboard.buttons.matching(
            NSPredicate(format: "label CONTAINS 'Add Widget'")
        ).firstMatch
        XCTAssertTrue(addWidgetButton.waitForExistence(timeout: 10), springboard.debugDescription)
        addWidgetButton.tap()

        let widgetSearchField = springboard.searchFields.firstMatch
        if widgetSearchField.waitForExistence(timeout: 5) {
            widgetSearchField.tap()
            widgetSearchField.typeText("PikaDex")
        }

        let appResult = springboard.cells.containing(.staticText, identifier: "PikaDex").firstMatch
        if appResult.waitForExistence(timeout: 10) {
            appResult.tap()
        } else {
            let appResultText = springboard.staticTexts["PikaDex"].firstMatch
            XCTAssertTrue(appResultText.waitForExistence(timeout: 10), springboard.debugDescription)
            appResultText.tap()
        }

        let widgetName = springboard.staticTexts["My Teams"].firstMatch
        XCTAssertTrue(widgetName.waitForExistence(timeout: 10), springboard.debugDescription)
        widgetName.tap()

        let addSelectedWidgetButton = springboard.buttons.matching(
            NSPredicate(format: "label CONTAINS 'Add Widget'")
        ).firstMatch
        XCTAssertTrue(addSelectedWidgetButton.waitForExistence(timeout: 10), springboard.debugDescription)
        addSelectedWidgetButton.tap()

        let doneEditingButton = springboard.buttons["Done"].firstMatch
        if doneEditingButton.waitForExistence(timeout: 5) {
            doneEditingButton.tap()
        }

        let widget = springboard.icons.matching(
            NSPredicate(format: "identifier == %@ AND value == %@", "PikaDex", "Widget")
        ).firstMatch
        XCTAssertTrue(widget.waitForExistence(timeout: 15), springboard.debugDescription)
        return widget
    }

    private func configure(
        _ widget: XCUIElement,
        toShow teamName: String,
        in springboard: XCUIApplication
    ) -> XCUIElement {
        widget.press(forDuration: 1.5)
        let editWidgetButton = springboard.buttons["Edit Widget"]
        XCTAssertTrue(editWidgetButton.waitForExistence(timeout: 10), springboard.debugDescription)
        editWidgetButton.tap()

        let chooseTeamButton = springboard.buttons["Choose"]
        XCTAssertTrue(chooseTeamButton.waitForExistence(timeout: 10), springboard.debugDescription)
        chooseTeamButton.tap()

        let selectedTeamCells = springboard.tables.cells
            .containing(.staticText, identifier: teamName)
        let selectedTeamCell = selectedTeamCells.firstMatch
        let selectedTeamCellIsReady = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "exists == true AND hittable == true AND enabled == true"),
            object: selectedTeamCell
        )
        guard XCTWaiter.wait(for: [selectedTeamCellIsReady], timeout: 10) == .completed else {
            XCTFail(
                "The selected team cell did not become enabled and hittable within 10 seconds.",
                file: #filePath,
                line: #line
            )
            return widget
        }
        guard selectedTeamCells.count == 1 else {
            XCTFail(
                "Expected exactly one selectable cell for team \(teamName).",
                file: #filePath,
                line: #line
            )
            return widget
        }
        selectedTeamCell.tap()

        let widgetConfigurationDescription = springboard.staticTexts[
            "Shows one of your teams."
        ].firstMatch
        XCTAssertTrue(
            widgetConfigurationDescription.waitForExistence(timeout: 10),
            springboard.debugDescription
        )
        XCTAssertTrue(springboard.buttons[teamName].exists, springboard.debugDescription)
        springboard.windows.firstMatch
            .coordinate(withNormalizedOffset: CGVector(dx: 0.5, dy: 0.85))
            .tap()

        let renderedTeam = springboard.staticTexts[teamName].firstMatch
        XCTAssertTrue(renderedTeam.waitForExistence(timeout: 15), springboard.debugDescription)
        XCTAssertFalse(widgetConfigurationDescription.exists, springboard.debugDescription)
        return renderedTeam
    }

    private func createTeam(
        named teamName: String,
        containing memberName: String,
        in app: XCUIApplication
    ) {
        if !app.navigationBars["Teams"].exists {
            let teamsButton = app.buttons["Teams"]
            XCTAssertTrue(teamsButton.waitForExistence(timeout: 10), app.debugDescription)
            teamsButton.tap()
        }

        XCTAssertFalse(app.staticTexts[teamName].exists, app.debugDescription)
        let toolbarButtons = app.navigationBars.buttons
        XCTAssertGreaterThan(toolbarButtons.count, 0, app.debugDescription)
        toolbarButtons.element(boundBy: toolbarButtons.count - 1).tap()

        let newTeams = app.staticTexts.matching(identifier: "New Team")
        XCTAssertTrue(newTeams.firstMatch.waitForExistence(timeout: 10), app.debugDescription)
        newTeams.element(boundBy: newTeams.count - 1).tap()

        let nameField = app.textFields["Name"]
        XCTAssertTrue(nameField.waitForExistence(timeout: 10), app.debugDescription)
        let originalName = nameField.value as? String ?? ""
        nameField.tap()
        nameField.typeText(
            String(repeating: XCUIKeyboardKey.delete.rawValue, count: originalName.count)
                + teamName
        )
        let keyboardDoneButton = app.keyboards.buttons["Done"]
        if keyboardDoneButton.exists {
            keyboardDoneButton.tap()
        } else {
            nameField.typeText("\n")
        }

        let addMemberButton = app.buttons["Add Team Member"]
        XCTAssertTrue(addMemberButton.waitForExistence(timeout: 10), app.debugDescription)
        addMemberButton.tap()

        let searchField = app.searchFields["Search for a Pokémon"]
        XCTAssertTrue(searchField.waitForExistence(timeout: 10), app.debugDescription)
        searchField.tap()
        searchField.typeText(memberName)

        let member = app.staticTexts[memberName].firstMatch
        XCTAssertTrue(member.waitForExistence(timeout: 10), app.debugDescription)
        member.tap()

        let homeButton = app.buttons["Home"]
        XCTAssertTrue(homeButton.waitForExistence(timeout: 10), app.debugDescription)
        homeButton.tap()

        let teamsButton = app.buttons["Teams"]
        XCTAssertTrue(teamsButton.waitForExistence(timeout: 10), app.debugDescription)
        teamsButton.tap()
        XCTAssertTrue(app.navigationBars["Teams"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts[teamName].waitForExistence(timeout: 10), app.debugDescription)
    }

    private enum TestEnvironmentError: Error {
        case missingProfileAuthorization
    }
}
