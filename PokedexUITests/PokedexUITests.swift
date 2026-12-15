import XCTest

final class PokedexUITests: XCTestCase {

    override func setUp() {
        super.setUp()
        continueAfterFailure = false
    }

    func testStorageFullRequiresAcknowledgment() throws {
        let app = XCUIApplication()
        app.launchEnvironment = try applicationEnvironment(includeInitializationToken: true)
        app.launchEnvironment["PIKADEX_TEST_STORAGE_FULL"] = "1"
        app.launch()
        let alert = app.alerts["Storage is full"]
        XCTAssertTrue(alert.waitForExistence(timeout: 15), app.debugDescription)
        XCTAssertTrue(alert.staticTexts["PikaDex cannot open or save its data. Free up storage, then reopen the app. Pending edits may not be saved."].exists)
        XCTAssertFalse(app.buttons["Choose Game"].exists)
        alert.buttons["Quit PikaDex"].tap()
        XCTAssertTrue(app.staticTexts["storage.acknowledged"].waitForExistence(timeout: 5), app.debugDescription)
        XCTAssertFalse(app.buttons["Choose Game"].exists)
        app.terminate()
        app.launchEnvironment = try applicationEnvironment(includeInitializationToken: false)
        app.launch()
        assertTestProfileActive(in: app)
    }

    func testHomeAndGameSelectionShowSupportedSections() throws {
        let app = try launchPokedex()
        let initialGame = homeGameHeader(in: app)
        XCTAssertTrue(initialGame.waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(initialGame.label.localizedCaseInsensitiveContains("Sword"), app.debugDescription)

        let chooseGame = app.buttons["Choose Game"]
        bringIntoView(chooseGame, in: app)
        chooseGame.tap()

        let letsGoPikachu = app.staticTexts.matching(
            NSPredicate(format: "label CONTAINS[c] %@ AND label CONTAINS[c] %@", "Let's Go", "Pikachu")
        ).firstMatch
        bringIntoView(letsGoPikachu, in: app)
        letsGoPikachu.tap()

        let selectedGame = homeGameHeader(in: app)
        XCTAssertTrue(selectedGame.waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(selectedGame.label.localizedCaseInsensitiveContains("Pikachu"), app.debugDescription)

        let machines = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] %@", "TM")).firstMatch
        bringIntoView(machines, in: app)
        XCTAssertTrue(machines.exists, app.debugDescription)
        XCTAssertFalse(app.buttons["Abilities"].exists, app.debugDescription)
    }

    func testPokemonSearchOpensDetailAndAbilityRelationship() throws {
        let app = try launchPokedex()
        ensureSwordSelected(in: app)
        openHomeSection("Pokémon", in: app)
        searchAndOpen("Pikachu", prompt: "Search for a Pokémon", in: app)

        XCTAssertTrue(app.navigationBars["Pikachu"].waitForExistence(timeout: 10), app.debugDescription)
        let abilityLink = app.buttons.matching(
            NSPredicate(format: "label CONTAINS[c] %@", "Static")
        ).firstMatch
        bringIntoView(abilityLink, in: app)
        abilityLink.tap()

        XCTAssertTrue(app.navigationBars["Static"].waitForExistence(timeout: 10), app.debugDescription)
        let abilityDescription = app.staticTexts.matching(
            NSPredicate(format: "label CONTAINS[c] %@", "electric")
        ).firstMatch
        XCTAssertTrue(abilityDescription.waitForExistence(timeout: 10), app.debugDescription)
    }

    func testReferenceSectionsOpenRepresentativeRecords() throws {
        let app = try launchPokedex()
        ensureSwordSelected(in: app)

        openHomeSection("Moves", in: app)
        searchAndOpen("Thunderbolt", prompt: "Search for a move", in: app)
        XCTAssertTrue(app.navigationBars["Thunderbolt"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts["Power"].exists, app.debugDescription)
        XCTAssertTrue(app.staticTexts["90"].exists, app.debugDescription)
        returnHome(in: app)

        openHomeSection("Abilities", in: app)
        searchAndOpen("Static", prompt: "Search for an ability", in: app)
        XCTAssertTrue(app.navigationBars["Static"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(
            app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "electric")).firstMatch.exists,
            app.debugDescription
        )
        returnHome(in: app)

        openHomeSection("Items", in: app)
        searchAndOpen("Potion", prompt: "Search for an item", in: app)
        XCTAssertTrue(app.navigationBars["Potion"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(
            app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "HP")).firstMatch.exists,
            app.debugDescription
        )
        returnHome(in: app)

        openHomeSection("Locations", in: app)
        searchAndOpen("Ballimere Lake", prompt: "Search for a location", in: app)
        XCTAssertTrue(app.navigationBars["Ballimere Lake"].waitForExistence(timeout: 10), app.debugDescription)
        returnHome(in: app)

        openHomeSection("Natures", in: app)
        let adamant = app.staticTexts["Adamant"].firstMatch
        bringIntoView(adamant, in: app)
        XCTAssertTrue(adamant.exists, app.debugDescription)
        returnHome(in: app)

        openHomeSection("Types", in: app)
        let electric = app.buttons["Electric"]
        bringIntoView(electric, in: app)
        electric.tap()
        XCTAssertTrue(app.navigationBars["Electric"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts["Type Effectiveness"].exists, app.debugDescription)
        let relatedMoves = app.buttons["Moves"]
        bringIntoView(relatedMoves, in: app)
        relatedMoves.tap()
        let thunderbolt = app.staticTexts["Thunderbolt"].firstMatch
        bringIntoView(thunderbolt, in: app)
        thunderbolt.tap()
        XCTAssertTrue(app.navigationBars["Thunderbolt"].waitForExistence(timeout: 10), app.debugDescription)
        returnHome(in: app)

        let machines = app.buttons.matching(NSPredicate(format: "label CONTAINS[c] %@", "TM")).firstMatch
        bringIntoView(machines, in: app)
        machines.tap()
        XCTAssertTrue(
            app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "TM")).firstMatch
                .waitForExistence(timeout: 10),
            app.debugDescription
        )
    }

    func testTeamsCanBeCreatedEditedAndReturnedTo() throws {
        let app = try launchPokedex()
        ensureSwordSelected(in: app)
        openHomeSection("Teams", in: app)

        let teamsNavigationBar = app.navigationBars["Teams"]
        XCTAssertTrue(teamsNavigationBar.waitForExistence(timeout: 10), app.debugDescription)
        let addTeamButtons = teamsNavigationBar.buttons.matching(identifier: "plus")
        let addTeamButton = addTeamButtons.firstMatch
        let addTeamButtonReady = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "exists == true AND enabled == true AND hittable == true"),
            object: addTeamButton
        )
        XCTAssertEqual(XCTWaiter.wait(for: [addTeamButtonReady], timeout: 10), .completed, app.debugDescription)
        XCTAssertEqual(addTeamButtons.count, 1, app.debugDescription)
        addTeamButton.tap()

        let newTeam = app.staticTexts.matching(identifier: "New Team").firstMatch
        XCTAssertTrue(newTeam.waitForExistence(timeout: 10), app.debugDescription)
        newTeam.tap()

        let teamName = "Journey \(String(UUID().uuidString.prefix(8)))"
        let nameField = app.textFields["Name"]
        XCTAssertTrue(nameField.waitForExistence(timeout: 10), app.debugDescription)
        let existingName = nameField.value as? String ?? ""
        nameField.tap()
        nameField.typeText(
            String(repeating: XCUIKeyboardKey.delete.rawValue, count: existingName.count) + teamName
        )
        let keyboardDone = app.keyboards.buttons["Done"]
        if keyboardDone.exists {
            keyboardDone.tap()
        }

        let addMember = app.buttons["Add Team Member"]
        XCTAssertTrue(addMember.waitForExistence(timeout: 10), app.debugDescription)
        addMember.tap()
        let memberSearch = app.searchFields["Search for a Pokémon"]
        XCTAssertTrue(memberSearch.waitForExistence(timeout: 10), app.debugDescription)
        memberSearch.tap()
        memberSearch.typeText("Pikachu")
        let pikachu = app.staticTexts["Pikachu"].firstMatch
        XCTAssertTrue(pikachu.waitForExistence(timeout: 10), app.debugDescription)
        pikachu.tap()

        let addedMember = app.staticTexts["Pikachu"]
        XCTAssertTrue(addedMember.waitForExistence(timeout: 10), app.debugDescription)
        addedMember.tap()
        app.buttons["Edit"].tap()
        let nickname = app.textFields["Nickname"]
        XCTAssertTrue(nickname.waitForExistence(timeout: 10), app.debugDescription)
        nickname.tap()
        let savedNickname = "Sparky"
        let oldName = nickname.value as? String ?? ""
        nickname.typeText(String(repeating: XCUIKeyboardKey.delete.rawValue, count: oldName.count) + savedNickname)
        let editorBack = app.navigationBars["Edit Team Member"].buttons.firstMatch
        XCTAssertTrue(editorBack.waitForExistence(timeout: 10), app.debugDescription)
        editorBack.tap()
        returnHome(in: app)
        openHomeSection("Teams", in: app)

        let savedTeam = app.staticTexts[teamName].firstMatch
        XCTAssertTrue(savedTeam.waitForExistence(timeout: 10), app.debugDescription)
        savedTeam.tap()
        XCTAssertEqual(app.textFields["Name"].value as? String, teamName, app.debugDescription)
        let savedMember = app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH %@", savedNickname)).firstMatch
        XCTAssertTrue(savedMember.waitForExistence(timeout: 10), app.debugDescription)
        savedMember.tap()
        app.buttons["Edit"].tap()
        XCTAssertTrue(nickname.waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertEqual(nickname.value as? String, savedNickname, app.debugDescription)
    }

    func testDualTypeSelectionShowsCombinedEffectiveness() throws {
        let app = try launchPokedex()
        ensureSwordSelected(in: app)
        openHomeSection("Dual Type Checker", in: app)

        selectType("Water", pickerIdentifier: "dual-type.first", in: app)
        selectType("Ground", pickerIdentifier: "dual-type.second", in: app)

        let combinedEffectiveness = app.staticTexts["4x"].firstMatch
        XCTAssertTrue(combinedEffectiveness.waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts["GRASS"].waitForExistence(timeout: 10), app.debugDescription)
    }

    func testDualTypeOpensWestSeaFormAndReturnsHome() throws {
        let app = try launchPokedex()
        openHomeSection("Dual Type Checker", in: app)
        selectType("Water", pickerIdentifier: "dual-type.first", in: app)
        selectType("Ground", pickerIdentifier: "dual-type.second", in: app)
        let west = app.buttons.matching(NSPredicate(format: "label CONTAINS %@ AND label CONTAINS %@",
                                                   "Gastrodon", "West Sea Form")).firstMatch
        bringIntoView(west, in: app)
        west.tap()
        XCTAssertTrue(app.navigationBars["Gastrodon"].waitForExistence(timeout: 10), app.debugDescription)
        let displayed = app.staticTexts["West Sea Form"].firstMatch
        bringIntoView(displayed, in: app)
        XCTAssertTrue(displayed.isHittable, app.debugDescription)
        app.navigationBars.buttons.element(boundBy: 0).tap()
        XCTAssertTrue(app.navigationBars["Dual Type Checker"].waitForExistence(timeout: 10), app.debugDescription)
        bringIntoView(west, in: app)
        returnHome(in: app)
    }

    func testBattleAssistantSelectionShowsMoveGuidance() throws {
        let app = try launchPokedex()
        ensureSwordSelected(in: app)
        openHomeSection("Battle Assistant", in: app)
        XCTAssertTrue(
            app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "Select a Pokémon and level"))
                .firstMatch.exists,
            app.debugDescription
        )

        let selectPokemon = app.staticTexts["Select Pokémon"].firstMatch
        XCTAssertTrue(selectPokemon.waitForExistence(timeout: 10), app.debugDescription)
        selectPokemon.tap()
        let searchField = app.searchFields["Search for a Pokémon"]
        XCTAssertTrue(searchField.waitForExistence(timeout: 10), app.debugDescription)
        searchField.tap()
        searchField.typeText("Pikachu")
        let pikachu = app.staticTexts["Pikachu"].firstMatch
        XCTAssertTrue(pikachu.waitForExistence(timeout: 10), app.debugDescription)
        pikachu.tap()

        XCTAssertTrue(app.navigationBars["Battle Assistant"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts["Move Type Recommendations"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts["GROUND"].waitForExistence(timeout: 10), app.debugDescription)

        let sliders = app.sliders
        let levelSlider = sliders.firstMatch
        XCTAssertTrue(levelSlider.waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertEqual(sliders.count, 1, app.debugDescription)
        XCTAssertTrue(levelSlider.isEnabled, app.debugDescription)
        XCTAssertTrue(levelSlider.isHittable, app.debugDescription)
        XCTAssertEqual(levelSlider.value as? String, "100", app.debugDescription)

        let moveRows = [
            ("Electro Ball", app.staticTexts["Electro Ball"].firstMatch),
            ("Thunder", app.staticTexts["Thunder"].firstMatch)
        ]
        var visibleMoves = Set<String>()
        for _ in 0..<12 {
            for (name, row) in moveRows where row.isHittable {
                visibleMoves.insert(name)
            }
            if visibleMoves.count == moveRows.count { break }
            app.swipeUp()
        }
        for (name, _) in moveRows {
            XCTAssertTrue(visibleMoves.contains(name), "Expected level 100 guidance to display \(name).\n\(app.debugDescription)")
        }
    }

    func testSettingsPreferencePersistsWithoutANewInitializationTokenAndStoreDismisses() throws {
        let app = try launchPokedex()
        openHomeSection("Settings", in: app)

        let heightPreference = app.switches["Show height in meters"]
        XCTAssertTrue(heightPreference.waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertEqual(heightPreference.value as? String, "1", app.debugDescription)
        heightPreference.coordinate(withNormalizedOffset: CGVector(dx: 0.9, dy: 0.5)).tap()
        let preferenceChanged = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "value == %@", "0"),
            object: heightPreference
        )
        XCTAssertEqual(XCTWaiter.wait(for: [preferenceChanged], timeout: 10), .completed)
        XCTAssertEqual(heightPreference.value as? String, "0", app.debugDescription)

        XCUIDevice.shared.press(.home)
        XCTAssertTrue(app.wait(for: .runningBackground, timeout: 10), app.debugDescription)
        app.terminate()
        app.launchEnvironment = try applicationEnvironment(includeInitializationToken: false)
        app.launch()
        assertTestProfileActive(in: app)
        dismissFirstLaunchSheets(in: app)
        openHomeSection("Settings", in: app)
        let persistedHeightPreference = app.switches["Show height in meters"]
        XCTAssertTrue(persistedHeightPreference.waitForExistence(timeout: 10), app.debugDescription)
        let preferenceRestored = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "value == %@", "0"),
            object: persistedHeightPreference
        )
        XCTAssertEqual(XCTWaiter.wait(for: [preferenceRestored], timeout: 10), .completed)
        XCTAssertEqual(persistedHeightPreference.value as? String, "0", app.debugDescription)

        let done = app.buttons["Done"]
        XCTAssertTrue(done.waitForExistence(timeout: 10), app.debugDescription)
        done.tap()
        XCTAssertTrue(homeGameHeader(in: app).waitForExistence(timeout: 10), app.debugDescription)
        openHomeSection("Store", in: app)
        XCTAssertTrue(app.navigationBars["Store"].waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(app.staticTexts["Unable to load store"].waitForExistence(timeout: 15), app.debugDescription)
        XCTAssertFalse(app.buttons["Restore Purchases"].exists, app.debugDescription)
        app.buttons["Done"].tap()
        XCTAssertTrue(homeGameHeader(in: app).waitForExistence(timeout: 10), app.debugDescription)
        app.terminate()
        app.launchEnvironment = try applicationEnvironment(includeInitializationToken: true)
        app.launch()
        assertTestProfileActive(in: app)
        dismissFirstLaunchSheets(in: app)
        openHomeSection("Settings", in: app)
        XCTAssertTrue(heightPreference.waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertEqual(heightPreference.value as? String, "1", app.debugDescription)
    }

    private func launchPokedex() throws -> XCUIApplication {
        let app = XCUIApplication()
        app.launchEnvironment = try applicationEnvironment(includeInitializationToken: true)
        app.launch()
        assertTestProfileActive(in: app)
        dismissFirstLaunchSheets(in: app)
        ensureSwordSelected(in: app)
        return app
    }

    private func applicationEnvironment(includeInitializationToken: Bool) throws -> [String: String] {
        let processEnvironment = ProcessInfo.processInfo.environment
        guard let simulatorIdentifier = processEnvironment["SIMULATOR_UDID"],
              UUID(uuidString: simulatorIdentifier) != nil,
              let simulatorName = processEnvironment["SIMULATOR_DEVICE_NAME"],
              let expectedSimulatorIdentifier = processEnvironment["PIKADEX_TEST_SIMULATOR_UDID"],
              expectedSimulatorIdentifier == simulatorIdentifier,
              let expectedSimulatorName = processEnvironment["PIKADEX_TEST_SIMULATOR_NAME"],
              expectedSimulatorName == simulatorName else {
            XCTFail("The UI test process is missing its disposable simulator identity.")
            throw TestEnvironmentError.missingSimulatorIdentity
        }

        var environment = [
            "PIKADEX_TEST_PROFILE": "isolated",
            "PIKADEX_TEST_SIMULATOR_UDID": simulatorIdentifier,
            "PIKADEX_TEST_SIMULATOR_NAME": simulatorName,
            "SIMULATOR_UDID": simulatorIdentifier,
            "SIMULATOR_DEVICE_NAME": simulatorName
        ]
        guard let runToken = processEnvironment["PIKADEX_TEST_PROFILE_TOKEN"],
              UUID(uuidString: runToken) != nil else {
            XCTFail("The UI test process is missing its run token.")
            throw TestEnvironmentError.missingInitializationToken
        }
        environment["PIKADEX_TEST_PROFILE_TOKEN"] = runToken
        if includeInitializationToken {
            environment["PIKADEX_TEST_RESET_TOKEN"] = UUID().uuidString
        }
        return environment
    }

    private func assertTestProfileActive(in app: XCUIApplication) {
        let marker = app.staticTexts["pokedex.appLaunchProfile.active"].firstMatch
        XCTAssertTrue(marker.waitForExistence(timeout: 15), app.debugDescription)
    }

    private func dismissFirstLaunchSheets(in app: XCUIApplication) {
        let done = app.buttons["Done"]
        if done.waitForExistence(timeout: 2) {
            done.tap()
        }
        let notNow = app.buttons["Not Now"]
        if notNow.waitForExistence(timeout: 2) {
            notNow.tap()
        }
    }

    private func ensureSwordSelected(in app: XCUIApplication) {
        let header = homeGameHeader(in: app)
        XCTAssertTrue(header.waitForExistence(timeout: 10), app.debugDescription)
        guard !header.label.localizedCaseInsensitiveContains("Sword") else { return }

        let chooseGame = app.buttons["Choose Game"]
        bringIntoView(chooseGame, in: app)
        chooseGame.tap()
        let sword = app.staticTexts.matching(NSPredicate(format: "label CONTAINS[c] %@", "Sword")).firstMatch
        bringIntoView(sword, in: app)
        sword.tap()
        let selectedGameHeader = homeGameHeader(in: app)
        let swordSelectionCompleted = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "label CONTAINS[c] %@", "Sword"),
            object: selectedGameHeader
        )
        XCTAssertEqual(
            XCTWaiter.wait(for: [swordSelectionCompleted], timeout: 10),
            .completed,
            app.debugDescription
        )
        XCTAssertTrue(selectedGameHeader.label.localizedCaseInsensitiveContains("Sword"), app.debugDescription)
    }

    private func homeGameHeader(in app: XCUIApplication) -> XCUIElement {
        app.staticTexts.matching(NSPredicate(format: "label BEGINSWITH[c] %@", "Pokémon ")).firstMatch
    }

    private func openHomeSection(_ title: String, in app: XCUIApplication) {
        let section = app.buttons[title]
        bringIntoView(section, in: app)
        XCTAssertTrue(section.isHittable, app.debugDescription)
        section.tap()
    }

    private func bringIntoView(
        _ element: XCUIElement,
        in app: XCUIApplication,
        maxSwipes: Int = 10
    ) {
        for _ in 0..<maxSwipes {
            if element.exists && element.isHittable { return }
            app.swipeUp()
        }
        XCTAssertTrue(element.waitForExistence(timeout: 10), app.debugDescription)
    }

    private func searchAndOpen(_ value: String, prompt: String, in app: XCUIApplication) {
        let searchField = app.searchFields[prompt]
        XCTAssertTrue(searchField.waitForExistence(timeout: 10), app.debugDescription)
        searchField.tap()
        searchField.typeText(value)
        let result = app.staticTexts[value].firstMatch
        XCTAssertTrue(result.waitForExistence(timeout: 10), app.debugDescription)
        result.tap()
    }

    private func returnHome(in app: XCUIApplication) {
        let home = app.buttons["Home"].firstMatch
        XCTAssertTrue(home.waitForExistence(timeout: 10), app.debugDescription)
        home.tap()
        XCTAssertTrue(homeGameHeader(in: app).waitForExistence(timeout: 10), app.debugDescription)
    }

    private func selectType(_ value: String, pickerIdentifier: String, in app: XCUIApplication) {
        let picker = app.descendants(matching: .any).matching(identifier: pickerIdentifier).firstMatch
        XCTAssertTrue(picker.waitForExistence(timeout: 10), app.debugDescription)
        picker.tap()

        let optionButton = app.buttons[value].firstMatch
        if optionButton.waitForExistence(timeout: 3) {
            optionButton.tap()
            return
        }
        let optionText = app.staticTexts[value].firstMatch
        if optionText.waitForExistence(timeout: 3) {
            optionText.tap()
            return
        }
        let wheel = app.pickerWheels.firstMatch
        XCTAssertTrue(wheel.waitForExistence(timeout: 10), app.debugDescription)
        wheel.adjust(toPickerWheelValue: value)
        let done = app.buttons["Done"]
        if done.exists {
            done.tap()
        }
    }

    private enum TestEnvironmentError: Error {
        case missingSimulatorIdentity
        case missingInitializationToken
    }
}
