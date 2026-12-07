import XCTest

final class PokedexUITests: XCTestCase {

    override func setUp() {
        super.setUp()
        continueAfterFailure = false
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

        let usefulLevelRange = 12...43
        let targetLevel = 27.5
        let sliderReadinessBudget: TimeInterval = 10
        // Three calls at the observed 3.315 seconds take just under ten seconds, leaving ten seconds for accessibility queries and a bounded value-change wait.
        let sliderInteractionBudget: TimeInterval = 20
        var diagnosticRecords: [String] = []

        func retainDiagnostics() {
            guard !diagnosticRecords.isEmpty else { return }
            XCTContext.runActivity(named: "Battle level selection diagnostics") { activity in
                let attachment = XCTAttachment(string: diagnosticRecords.joined(separator: "\n\n"))
                attachment.name = "Battle level selection diagnostics"
                attachment.lifetime = .keepAlways
                activity.add(attachment)
            }
        }

        func failReadiness(_ reason: String, startedAt: TimeInterval) {
            let elapsed = ProcessInfo.processInfo.systemUptime - startedAt
            diagnosticRecords.append(
                "Slider readiness failed after \(String(format: "%.3f", elapsed)) seconds.\nReason: \(reason)"
            )
            retainDiagnostics()
            XCTFail(reason)
        }

        func parsedLevel(_ value: String?) -> Int? {
            guard let value, let level = Int(value), (1...100).contains(level) else { return nil }
            return level
        }

        func distanceFromUsefulRange(_ level: Int) -> Int {
            if usefulLevelRange.contains(level) { return 0 }
            return level < usefulLevelRange.lowerBound
                ? usefulLevelRange.lowerBound - level
                : level - usefulLevelRange.upperBound
        }

        func positionBracketedByObservedLevels(
            in observations: [(position: Double, level: Int)]
        ) -> Double? {
            let ordered = observations.sorted { $0.level < $1.level }
            guard ordered.count > 1 else { return nil }
            for index in 0..<(ordered.count - 1) {
                let lower = ordered[index]
                let upper = ordered[index + 1]
                guard Double(lower.level) <= targetLevel,
                      targetLevel <= Double(upper.level),
                      upper.level > lower.level else { continue }
                let fraction = (targetLevel - Double(lower.level)) / Double(upper.level - lower.level)
                return lower.position + (upper.position - lower.position) * fraction
            }
            return nil
        }

        func requestedPosition(
            forAdjustment adjustmentNumber: Int,
            currentLevel: Int,
            observations: [(position: Double, level: Int)]
        ) -> Double? {
            if adjustmentNumber == 1 { return 0.25 }
            if let bracketedPosition = positionBracketedByObservedLevels(in: observations) {
                return bracketedPosition
            }
            if currentLevel > usefulLevelRange.upperBound { return 0.0 }
            if currentLevel < usefulLevelRange.lowerBound { return 1.0 }
            return nil
        }

        let recordedFollowUpPosition = requestedPosition(
            forAdjustment: 2,
            currentLevel: 68,
            observations: [
                (position: 1.0, level: 100),
                (position: 0.25, level: 68)
            ]
        )
        guard let recordedFollowUpPosition else {
            XCTFail("The level adjustment strategy could not derive a follow-up position after observed progress.")
            return
        }
        XCTAssertEqual(recordedFollowUpPosition, 0.0, accuracy: 0.000_001)
        diagnosticRecords.append(
            "Follow-up strategy check: observed levels 100 at position 1.0 and 68 at 0.25; next position was \(recordedFollowUpPosition)."
        )

        let readinessStartedAt = ProcessInfo.processInfo.systemUptime
        let readinessDeadline = readinessStartedAt + sliderReadinessBudget
        let levelSliders = app.sliders
        let levelSlider = levelSliders.firstMatch
        guard levelSlider.waitForExistence(
            timeout: max(0, readinessDeadline - ProcessInfo.processInfo.systemUptime)
        ) else {
            failReadiness("The battle level slider did not appear within the readiness budget.", startedAt: readinessStartedAt)
            return
        }
        guard ProcessInfo.processInfo.systemUptime <= readinessDeadline else {
            failReadiness("The battle level slider appeared after the readiness budget expired.", startedAt: readinessStartedAt)
            return
        }
        let sliderCount = levelSliders.count
        guard sliderCount == 1 else {
            failReadiness("Expected one battle level slider, found \(sliderCount).", startedAt: readinessStartedAt)
            return
        }
        guard ProcessInfo.processInfo.systemUptime <= readinessDeadline else {
            failReadiness("The slider uniqueness check exceeded the readiness budget.", startedAt: readinessStartedAt)
            return
        }
        let levelSliderReady = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "exists == true AND enabled == true AND hittable == true"),
            object: levelSlider
        )
        let readinessWaitStartedAt = ProcessInfo.processInfo.systemUptime
        let readinessResult = XCTWaiter.wait(
            for: [levelSliderReady],
            timeout: max(0, readinessDeadline - readinessWaitStartedAt)
        )
        let readinessWaitDuration = ProcessInfo.processInfo.systemUptime - readinessWaitStartedAt
        guard readinessResult == .completed else {
            failReadiness("The unique slider did not become enabled and hittable within the readiness budget.", startedAt: readinessStartedAt)
            return
        }
        guard ProcessInfo.processInfo.systemUptime <= readinessDeadline else {
            failReadiness("The slider readiness predicate completed after the readiness budget expired.", startedAt: readinessStartedAt)
            return
        }
        let initialLevelValue = levelSlider.value as? String
        let readinessDuration = ProcessInfo.processInfo.systemUptime - readinessStartedAt
        guard ProcessInfo.processInfo.systemUptime <= readinessDeadline else {
            failReadiness("Slider state checks exceeded the readiness budget.", startedAt: readinessStartedAt)
            return
        }
        guard let initialLevel = parsedLevel(initialLevelValue) else {
            failReadiness(
                "The slider exposed a missing, malformed, or out-of-range initial level value: \(initialLevelValue ?? "<missing or non-string>").",
                startedAt: readinessStartedAt
            )
            return
        }
        diagnosticRecords.append(
            "Slider readiness duration: \(String(format: "%.3f", readinessDuration)) seconds (budget \(sliderReadinessBudget)).\nReadiness wait duration: \(String(format: "%.3f", readinessWaitDuration)) seconds; result: \(readinessResult).\nThe readiness predicate confirmed existence, enabled state, and hittability.\nInitial observed level: \(initialLevel)."
        )
        guard initialLevel == 100 else {
            failReadiness(
                "The isolated Battle Assistant slider must start at level 100; observed \(initialLevel).",
                startedAt: readinessStartedAt
            )
            return
        }

        // Later positions interpolate observed levels, then use the track end in the direction of the target when observations do not bracket it.
        let interactionStartedAt = ProcessInfo.processInfo.systemUptime
        let interactionDeadline = interactionStartedAt + sliderInteractionBudget

        var observations: [(position: Double, level: Int)] = [
            (position: Double(initialLevel - 1) / 99, level: initialLevel)
        ]
        var currentLevel = initialLevel
        var selectedLevel: Int?
        var actualAdjustmentCount = 0
        var interactionFailure: String?

        for adjustmentNumber in 1...3 {
            if usefulLevelRange.contains(currentLevel) {
                selectedLevel = currentLevel
                break
            }

            guard let requestedSliderPosition = requestedPosition(
                forAdjustment: adjustmentNumber,
                currentLevel: currentLevel,
                observations: observations
            ) else {
                interactionFailure = "No new slider position could be derived from the observed levels."
                break
            }

            guard (0.0...1.0).contains(requestedSliderPosition) else {
                interactionFailure = "No valid normalized slider position could be derived from the observed levels."
                diagnosticRecords.append(
                    "Adjustment \(adjustmentNumber): derived position \(requestedSliderPosition) outside 0...1."
                )
                break
            }

            if observations.contains(where: { abs($0.position - requestedSliderPosition) < 0.000_001 }) {
                interactionFailure = "No new adjustment position could be derived; the requested position was already observed."
                diagnosticRecords.append(
                    "Adjustment \(adjustmentNumber): requested position \(requestedSliderPosition) was already observed at current level \(currentLevel)."
                )
                break
            }

            let remainingBeforeGesture = interactionDeadline - ProcessInfo.processInfo.systemUptime
            guard remainingBeforeGesture > 0 else {
                interactionFailure = "The interaction deadline expired before adjustment \(adjustmentNumber)."
                diagnosticRecords.append(
                    "Adjustment \(adjustmentNumber) was not attempted. Requested position: \(requestedSliderPosition); current level: \(currentLevel); remaining budget: \(String(format: "%.3f", max(0, remainingBeforeGesture))) seconds."
                )
                break
            }

            actualAdjustmentCount += 1
            let previousLevel = currentLevel
            let adjustmentStartedAt = ProcessInfo.processInfo.systemUptime
            levelSlider.adjust(toNormalizedSliderPosition: requestedSliderPosition)
            let adjustmentDuration = ProcessInfo.processInfo.systemUptime - adjustmentStartedAt
            let immediateReadStartedAt = ProcessInfo.processInfo.systemUptime
            let immediateValue = levelSlider.value as? String
            let immediateReadDuration = ProcessInfo.processInfo.systemUptime - immediateReadStartedAt
            var resultingValue = immediateValue
            var resultingLevel = parsedLevel(immediateValue)
            let predicateWaitNeeded = resultingLevel == nil || resultingLevel == previousLevel
            var predicateWaitDuration: TimeInterval = 0
            var predicateWaitOutcome = predicateWaitNeeded
                ? "pending; immediate value was unchanged or invalid"
                : "not needed; immediate value changed"
            var resultingReadDuration = immediateReadDuration

            if predicateWaitNeeded {
                let valueChanged = XCTNSPredicateExpectation(
                    predicate: NSPredicate(
                        format: "value MATCHES %@ AND value != %@",
                        "^(?:0?[1-9]|[1-9][0-9]|100)$",
                        String(previousLevel)
                    ),
                    object: levelSlider
                )
                let predicateWaitStartedAt = ProcessInfo.processInfo.systemUptime
                let remainingForWait = interactionDeadline - ProcessInfo.processInfo.systemUptime
                if remainingForWait > 0 {
                    let waitResult = XCTWaiter.wait(for: [valueChanged], timeout: remainingForWait)
                    predicateWaitDuration = ProcessInfo.processInfo.systemUptime - predicateWaitStartedAt
                    predicateWaitOutcome = String(describing: waitResult)
                    let resultingReadStartedAt = ProcessInfo.processInfo.systemUptime
                    resultingValue = levelSlider.value as? String
                    resultingLevel = parsedLevel(resultingValue)
                    resultingReadDuration = ProcessInfo.processInfo.systemUptime - resultingReadStartedAt
                } else {
                    predicateWaitOutcome = "not started; interaction deadline had expired"
                }
            }

            let resultingDistance = resultingLevel.map(distanceFromUsefulRange)
            let remainingAfterObservation = interactionDeadline - ProcessInfo.processInfo.systemUptime
            var observationOutcome = "accepted"
            if resultingLevel == nil {
                if remainingAfterObservation <= 0 {
                    observationOutcome = "malformed or out-of-range slider value; interaction deadline exhausted before a valid value was observed"
                    interactionFailure = "The slider exposed a missing, malformed, or out-of-range value, and the interaction deadline expired before a valid level was observed."
                } else {
                    observationOutcome = "malformed or out-of-range slider value after the bounded predicate wait"
                    interactionFailure = "The slider exposed a missing, malformed, or out-of-range value after adjustment \(adjustmentNumber)."
                }
            } else if resultingLevel == previousLevel {
                if remainingAfterObservation <= 0 {
                    observationOutcome = "slider value unchanged; interaction deadline exhausted while waiting"
                    interactionFailure = "The slider value remained unchanged and the interaction deadline expired."
                } else {
                    observationOutcome = "slider value unchanged after the bounded predicate wait"
                    interactionFailure = "The slider value did not change after adjustment \(adjustmentNumber)."
                }
            } else if let resultingDistance,
                      resultingDistance >= distanceFromUsefulRange(previousLevel) {
                observationOutcome = "adjustment moved away from the target range or made no measurable progress"
                interactionFailure = "Adjustment \(adjustmentNumber) did not move the selected level toward 12...43."
            } else if remainingAfterObservation <= 0 {
                observationOutcome = "progress observed after the interaction deadline"
                interactionFailure = "The interaction deadline expired before the new level could be accepted."
            }

            diagnosticRecords.append([
                "Adjustment \(adjustmentNumber) of at most three; actual adjustments so far: \(actualAdjustmentCount).",
                "Requested normalized position: \(requestedSliderPosition).",
                "Previous level: \(previousLevel); distance before: \(distanceFromUsefulRange(previousLevel)).",
                "Gesture duration: \(String(format: "%.3f", adjustmentDuration)) seconds.",
                "Immediate accessibility value: \(immediateValue ?? "<missing or non-string>"); read duration: \(String(format: "%.3f", immediateReadDuration)) seconds.",
                "Predicate wait needed: \(predicateWaitNeeded); duration: \(String(format: "%.3f", predicateWaitDuration)) seconds; outcome: \(predicateWaitOutcome).",
                "Resulting accessibility value: \(resultingValue ?? "<missing or non-string>"); resulting level: \(resultingLevel.map(String.init) ?? "<invalid>"); final read duration: \(String(format: "%.3f", resultingReadDuration)) seconds.",
                "Distance after: \(resultingDistance.map(String.init) ?? "<invalid>"); remaining interaction budget: \(String(format: "%.3f", max(0, remainingAfterObservation))) seconds.",
                "Outcome: \(observationOutcome)."
            ].joined(separator: "\n"))

            guard interactionFailure == nil, let nextLevel = resultingLevel else { break }
            observations.append((position: requestedSliderPosition, level: nextLevel))
            currentLevel = nextLevel
            if usefulLevelRange.contains(nextLevel) {
                selectedLevel = nextLevel
                break
            }
        }

        if selectedLevel == nil, interactionFailure == nil {
            interactionFailure = "The target range was not reached within three actual adjustment attempts; the last observed level was \(currentLevel)."
        }
        if let interactionFailure {
            diagnosticRecords.append("Selection failure: \(interactionFailure)")
            retainDiagnostics()
            XCTFail(interactionFailure)
            return
        }

        guard let selectedLevel else {
            diagnosticRecords.append("Selection failure: no selected level was recorded.")
            retainDiagnostics()
            XCTFail("The target range was not selected.")
            return
        }
        diagnosticRecords.append(
            "Selected level: \(selectedLevel); interaction duration: \(String(format: "%.3f", ProcessInfo.processInfo.systemUptime - interactionStartedAt)) seconds; actual adjustments: \(actualAdjustmentCount)."
        )
        retainDiagnostics()
        let selectedLevelValue = String(selectedLevel)
        XCTContext.runActivity(named: "Record selected battle level") { activity in
            let attachment = XCTAttachment(string: selectedLevelValue)
            attachment.name = "Selected level: \(selectedLevel)"
            attachment.lifetime = .keepAlways
            activity.add(attachment)
        }

        let possibleMoves = app.staticTexts["Possible Moves (based on level)"].firstMatch
        bringIntoView(possibleMoves, in: app)
        XCTAssertTrue(possibleMoves.isHittable, app.debugDescription)

        let electroBall = app.staticTexts["Electro Ball"].firstMatch
        bringIntoView(electroBall, in: app)
        XCTAssertTrue(electroBall.isHittable, app.debugDescription)

        let thunder = app.staticTexts["Thunder"].firstMatch
        let movesFooter = app.staticTexts.matching(
            NSPredicate(format: "label CONTAINS[c] %@", "This list may not include special moves")
        ).firstMatch
        bringIntoView(movesFooter, in: app)
        XCTAssertTrue(movesFooter.isHittable, app.debugDescription)
        XCTAssertFalse(thunder.exists, app.debugDescription)

        for _ in 0..<8 where !levelSlider.isHittable {
            app.swipeDown()
        }
        XCTAssertTrue(levelSlider.isHittable, app.debugDescription)
        levelSlider.adjust(toNormalizedSliderPosition: 1.0)
        let maximumLevelSelected = XCTNSPredicateExpectation(
            predicate: NSPredicate(format: "value == %@", "100"),
            object: levelSlider
        )
        XCTAssertEqual(XCTWaiter.wait(for: [maximumLevelSelected], timeout: 10), .completed)
        bringIntoView(thunder, in: app)
        XCTAssertTrue(thunder.isHittable, app.debugDescription)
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

    func testTeamDeepLinkChangesGameAndOpensTeams() throws {
        let app = try launchPokedex()
        let deepLink = try XCTUnwrap(URL(string: "pikadex://teams?game=shield"))
        app.open(deepLink)

        XCTAssertTrue(app.navigationBars["Teams"].waitForExistence(timeout: 10), app.debugDescription)
        app.buttons["Home"].tap()
        let selectedGame = homeGameHeader(in: app)
        XCTAssertTrue(selectedGame.waitForExistence(timeout: 10), app.debugDescription)
        XCTAssertTrue(selectedGame.label.localizedCaseInsensitiveContains("Shield"), app.debugDescription)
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
        XCTAssertTrue(homeGameHeader(in: app).waitForExistence(timeout: 10), app.debugDescription)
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
