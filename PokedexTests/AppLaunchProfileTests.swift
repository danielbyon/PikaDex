import Foundation
import XCTest

@testable import PikaDex

final class AppLaunchProfileTests: XCTestCase {

    private let appGroupSuite = "AppLaunchProfileTests.\(UUID().uuidString)"
    private let standardSuite = "AppLaunchProfileStandard.\(UUID().uuidString)"
    private let simulatorID = UUID(uuidString: "A2B5A0A1-7A4C-4D63-9F45-143B81A9EC22")!
    private let runID = UUID()
    private let token = UUID(uuidString: "2E32DC29-89DE-4A3C-BC57-89B045A7CB8D")!
    private let simulatorName = "PikaDex UI Journey Disposable 2E32DC29"

    private var appGroupDefaults: UserDefaults { UserDefaults(suiteName: appGroupSuite)! }
    private var standardDefaults: UserDefaults { UserDefaults(suiteName: standardSuite)! }

    override func setUp() {
        super.setUp()
        appGroupDefaults.removePersistentDomain(forName: appGroupSuite)
        standardDefaults.removePersistentDomain(forName: standardSuite)
    }

    override func tearDown() {
        appGroupDefaults.removePersistentDomain(forName: appGroupSuite)
        standardDefaults.removePersistentDomain(forName: standardSuite)
        super.tearDown()
    }

    func testMissingTestProfileEnvironmentSelectsProductionWithoutReset() throws {
        var resetCount = 0

        let profile = try AppLaunchProfile.initialize(
            environment: [:],
            appGroupDefaults: appGroupDefaults
        ) {
            resetCount += 1
        }

        XCTAssertEqual(profile, .production)
        XCTAssertEqual(resetCount, 0)
    }

    func testMissingEnvironmentCannotIgnoreAnExistingTestProfileMarker() throws {
        try storeMarker(simulatorID: simulatorID, token: token, state: .initialized)

        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: [:],
                appGroupDefaults: appGroupDefaults,
                resetUserData: { XCTFail("A stored test profile must not fall through to production") }
            )
        )
    }

    func testSimulatorBuildConditionControlsDestructiveInitialization() throws {
        var resets = 0
        let inputs = environment(token: token)
        #if DEBUG && targetEnvironment(simulator)
        XCTAssertTrue(try AppLaunchProfile.initialize(environment: inputs, appGroupDefaults: appGroupDefaults) {
            resets += 1
        }.isIsolatedForTesting)
        XCTAssertEqual(resets, 1)
        #else
        XCTAssertThrowsError(try AppLaunchProfile.initialize(environment: inputs, appGroupDefaults: appGroupDefaults) {
            resets += 1
        })
        XCTAssertEqual(resets, 0)
        #endif
    }

    func testAnotherRunCannotResetOrResumeTheFixture() throws {
        try storeMarker(simulatorID: simulatorID, token: token, state: .initialized)
        for reset in [nil, UUID()] {
            var inputs = environment(token: reset)
            inputs[AppLaunchProfile.runIdentifierEnvironmentKey] = UUID().uuidString
            XCTAssertThrowsError(try AppLaunchProfile.initialize(environment: inputs, appGroupDefaults: appGroupDefaults) {
                XCTFail("Another run must not reset the fixture")
            })
        }
    }

    func testFirstAuthorizedLaunchResetsOnceAndRecordsCompletion() throws {
        var resetCount = 0
        var markerDuringReset: AppLaunchProfile.Marker?

        let profile = try AppLaunchProfile.initialize(
            environment: environment(token: token),
            appGroupDefaults: appGroupDefaults
        ) {
            resetCount += 1
            markerDuringReset = try self.marker()
        }

        XCTAssertEqual(profile, .isolatedForTesting(simulatorIdentifier: simulatorID))
        XCTAssertEqual(resetCount, 1)
        XCTAssertEqual(markerDuringReset?.state, .initializing)
        XCTAssertEqual(try marker().state, .initialized)
    }

    func testRelaunchWithoutInitializationTokenKeepsTheInitializedProfile() throws {
        var resetCount = 0
        _ = try AppLaunchProfile.initialize(
            environment: environment(token: token),
            appGroupDefaults: appGroupDefaults
        ) {
            resetCount += 1
        }

        let profile = try AppLaunchProfile.initialize(
            environment: environment(token: nil),
            appGroupDefaults: appGroupDefaults
        ) {
            resetCount += 1
        }

        XCTAssertEqual(profile, .isolatedForTesting(simulatorIdentifier: simulatorID))
        XCTAssertEqual(resetCount, 1)
    }

    func testSameInitializationTokenDoesNotResetAnInitializedProfile() throws {
        var resetCount = 0
        for _ in 0..<2 {
            _ = try AppLaunchProfile.initialize(
                environment: environment(token: token),
                appGroupDefaults: appGroupDefaults
            ) {
                resetCount += 1
            }
        }

        XCTAssertEqual(resetCount, 1)
    }

    func testNewInitializationTokenResetsOnceAndThenBecomesStable() throws {
        var resetCount = 0
        _ = try AppLaunchProfile.initialize(
            environment: environment(token: token),
            appGroupDefaults: appGroupDefaults
        ) {
            resetCount += 1
        }

        let nextToken = UUID()
        for _ in 0..<2 {
            _ = try AppLaunchProfile.initialize(
                environment: environment(token: nextToken),
                appGroupDefaults: appGroupDefaults
            ) {
                resetCount += 1
            }
        }

        XCTAssertEqual(resetCount, 2)
        XCTAssertEqual(try marker().initializationToken, nextToken)
        XCTAssertEqual(try marker().state, .initialized)
    }

    func testIncompleteAuthorizationFailsClosedInsteadOfSelectingProduction() {
        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: [AppLaunchProfile.profileEnvironmentKey: AppLaunchProfile.profileEnvironmentValue],
                appGroupDefaults: appGroupDefaults,
                resetUserData: { XCTFail("Incomplete authorization must not reset data") }
            )
        )
    }

    func testActualSimulatorIdentifierMismatchCannotAuthorizeAReset() {
        var launchEnvironment = environment(token: UUID())
        launchEnvironment["SIMULATOR_UDID"] = UUID().uuidString
        var resetCount = 0

        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: launchEnvironment,
                appGroupDefaults: appGroupDefaults
            ) {
                resetCount += 1
            }
        )

        XCTAssertEqual(resetCount, 0)
    }

    func testActualSimulatorNameMismatchCannotAuthorizeAReset() {
        var launchEnvironment = environment(token: UUID())
        launchEnvironment["SIMULATOR_DEVICE_NAME"] = "PikaDex Other Disposable"
        var resetCount = 0

        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: launchEnvironment,
                appGroupDefaults: appGroupDefaults
            ) {
                resetCount += 1
            }
        )

        XCTAssertEqual(resetCount, 0)
    }

    func testMissingInitializationTokenCannotInitializeAnUnmarkedProfile() {
        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: environment(token: nil),
                appGroupDefaults: appGroupDefaults,
                resetUserData: { XCTFail("An initial profile requires an authorization token") }
            )
        )
    }

    func testMalformedMarkerCannotAuthorizeAReset() {
        appGroupDefaults.set(Data("not a profile marker".utf8), forKey: AppLaunchProfile.markerDefaultsKey)
        var resetCount = 0

        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: environment(token: UUID()),
                appGroupDefaults: appGroupDefaults
            ) {
                resetCount += 1
            }
        )

        XCTAssertEqual(resetCount, 0)
    }

    func testIncompleteMarkerCannotAuthorizeAReset() throws {
        let incompleteMarker = Data(
            "{\"simulatorIdentifier\":\"\(simulatorID.uuidString)\",\"initializationToken\":\"\(token.uuidString)\"}".utf8
        )
        appGroupDefaults.set(incompleteMarker, forKey: AppLaunchProfile.markerDefaultsKey)
        var resetCount = 0

        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: environment(token: UUID()),
                appGroupDefaults: appGroupDefaults
            ) {
                resetCount += 1
            }
        )

        XCTAssertEqual(resetCount, 0)
    }

    func testMarkerForAnotherSimulatorCannotAuthorizeAReset() throws {
        let otherSimulatorID = UUID()
        try storeMarker(simulatorID: otherSimulatorID, token: token, state: .initialized)
        var resetCount = 0

        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: environment(token: UUID()),
                appGroupDefaults: appGroupDefaults
            ) {
                resetCount += 1
            }
        )

        XCTAssertEqual(resetCount, 0)
    }

    func testFailedResetLeavesAnIncompleteMarkerAndCannotRetryAutomatically() throws {
        var resetCount = 0
        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: environment(token: token),
                appGroupDefaults: appGroupDefaults,
                resetUserData: {
                    resetCount += 1
                    throw TestResetError.failed
                }
            )
        )

        XCTAssertEqual(try marker().state, .initializing)
        XCTAssertThrowsError(
            try AppLaunchProfile.initialize(
                environment: environment(token: UUID()),
                appGroupDefaults: appGroupDefaults
            ) {
                resetCount += 1
            }
        )
        XCTAssertEqual(resetCount, 1)
    }

    func testResetPreservesProfileControlAndClearsOnlyIsolatedApplicationState() throws {
        let markerData = try JSONEncoder().encode(
            AppLaunchProfile.Marker(
                runIdentifier: runID,
                simulatorIdentifier: simulatorID,
                initializationToken: token,
                state: .initializing
            )
        )
        appGroupDefaults.set(markerData, forKey: AppLaunchProfile.markerDefaultsKey)
        appGroupDefaults.set("teams", forKey: "teams-sword")
        standardDefaults.set(true, forKey: "preferredColorScheme")
        let databaseDirectory = FileManager.default.temporaryDirectory
            .appendingPathComponent(UUID().uuidString, isDirectory: true)
            .appendingPathComponent("PikaDex Test Profile Data", isDirectory: true)
        try FileManager.default.createDirectory(at: databaseDirectory, withIntermediateDirectories: true)
        try Data("fixture".utf8).write(to: databaseDirectory.appendingPathComponent("UserData.sqlite"))

        try AppLaunchProfile.resetApplicationState(
            appGroupDefaults: appGroupDefaults,
            standardDefaults: standardDefaults,
            standardDomain: standardSuite,
            userDataDirectoryURL: databaseDirectory
        )

        XCTAssertEqual(appGroupDefaults.data(forKey: AppLaunchProfile.markerDefaultsKey), markerData)
        XCTAssertNil(appGroupDefaults.object(forKey: "teams-sword"))
        XCTAssertNil(standardDefaults.object(forKey: "preferredColorScheme"))
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: databaseDirectory.path), [])
        try FileManager.default.removeItem(at: databaseDirectory)
    }

    private func environment(token: UUID?) -> [String: String] {
        var values = [
            AppLaunchProfile.runIdentifierEnvironmentKey: runID.uuidString,
            AppLaunchProfile.profileEnvironmentKey: AppLaunchProfile.profileEnvironmentValue,
            AppLaunchProfile.simulatorIdentifierEnvironmentKey: simulatorID.uuidString,
            AppLaunchProfile.simulatorNameEnvironmentKey: simulatorName,
            "SIMULATOR_UDID": simulatorID.uuidString,
            "SIMULATOR_DEVICE_NAME": simulatorName
        ]
        if let token {
            values[AppLaunchProfile.initializationTokenEnvironmentKey] = token.uuidString
        }
        return values
    }

    private func marker() throws -> AppLaunchProfile.Marker {
        let data = try XCTUnwrap(appGroupDefaults.data(forKey: AppLaunchProfile.markerDefaultsKey))
        return try JSONDecoder().decode(AppLaunchProfile.Marker.self, from: data)
    }

    private func storeMarker(
        simulatorID: UUID,
        token: UUID,
        state: AppLaunchProfile.Marker.State
    ) throws {
        let data = try JSONEncoder().encode(
            AppLaunchProfile.Marker(
                runIdentifier: runID,
                simulatorIdentifier: simulatorID,
                initializationToken: token,
                state: state
            )
        )
        appGroupDefaults.set(data, forKey: AppLaunchProfile.markerDefaultsKey)
    }

    private enum TestResetError: Error {
        case failed
    }
}
