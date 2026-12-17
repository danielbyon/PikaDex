import Foundation

/// Selects production dependencies or a test profile authorized for one simulator.
enum AppLaunchProfile: Equatable {

    case production
    #if DEBUG && targetEnvironment(simulator)
    case hostedXCTest(bundlePath: String)
    #endif
    case isolatedForTesting(simulatorIdentifier: UUID)

    static let profileEnvironmentKey = "PIKADEX_TEST_PROFILE"
    static let profileEnvironmentValue = "isolated"
    static let runIdentifierEnvironmentKey = "PIKADEX_TEST_PROFILE_TOKEN"
    static let initializationTokenEnvironmentKey = "PIKADEX_TEST_RESET_TOKEN"
    static let simulatorIdentifierEnvironmentKey = "PIKADEX_TEST_SIMULATOR_UDID"
    static let simulatorNameEnvironmentKey = "PIKADEX_TEST_SIMULATOR_NAME"
    static let markerDefaultsKey = "com.danielbyon.pokepedia.appLaunchProfile"

    var isIsolatedForTesting: Bool {
        if case .isolatedForTesting = self { return true }
        return false
    }

    /// Resumes an initialized profile or resets data after checking the simulator identity.
    static func initialize(
        environment: [String: String],
        appGroupDefaults: UserDefaults,
        resetUserData: () throws -> Void
    ) throws -> AppLaunchProfile {
        let profileKeys = [
            runIdentifierEnvironmentKey,
            profileEnvironmentKey,
            initializationTokenEnvironmentKey,
            simulatorIdentifierEnvironmentKey,
            simulatorNameEnvironmentKey
        ]
        guard profileKeys.contains(where: { environment[$0] != nil }) else {
            guard appGroupDefaults.object(forKey: markerDefaultsKey) == nil else {
                throw AppLaunchProfileError.incompleteAuthorization
            }
            #if DEBUG && targetEnvironment(simulator)
            // Only a fully authorized journey can request the storage failure fixture.
            guard environment["PIKADEX_TEST_STORAGE_FULL"] == nil else {
                throw AppLaunchProfileError.incompleteAuthorization
            }
            let hostKeys = ["XCTestConfigurationFilePath", "XCTestBundlePath", "XCTestSessionIdentifier", "XCInjectBundleInto"]
            if hostKeys.contains(where: { environment[$0] != nil }) {
                // Xcode 27.2 supplies an empty configuration path for app-hosted tests.
                guard environment["XCTestConfigurationFilePath"] != nil,
                      let session = environment["XCTestSessionIdentifier"], UUID(uuidString: session) != nil,
                      let bundle = environment["XCTestBundlePath"],
                      ["PlugIns/PokedexTests.xctest", "PlugIns/PokedexWidgetExtensionTests.xctest",
                       "PlugIns/PokedexConcurrencyTests.xctest"].contains(bundle) else {
                    throw AppLaunchProfileError.incompleteAuthorization
                }
                return .hostedXCTest(bundlePath: bundle)
            }
            #endif
            return .production
        }

        #if DEBUG && targetEnvironment(simulator)
        guard let runIdentifier = environment[runIdentifierEnvironmentKey].flatMap(UUID.init(uuidString:)),
              environment[profileEnvironmentKey] == profileEnvironmentValue,
              let simulatorValue = environment[simulatorIdentifierEnvironmentKey],
              let simulatorIdentifier = UUID(uuidString: simulatorValue),
              let actualSimulatorValue = environment["SIMULATOR_UDID"],
              UUID(uuidString: actualSimulatorValue) == simulatorIdentifier,
              let simulatorName = environment[simulatorNameEnvironmentKey],
              environment["SIMULATOR_DEVICE_NAME"] == simulatorName,
              simulatorName.hasPrefix("PikaDex "),
              simulatorName.contains(" Disposable ") else {
            throw AppLaunchProfileError.incompleteAuthorization
        }

        let initializationToken: UUID?
        if let tokenValue = environment[initializationTokenEnvironmentKey] {
            guard let token = UUID(uuidString: tokenValue) else {
                throw AppLaunchProfileError.invalidInitializationToken
            }
            initializationToken = token
        } else {
            initializationToken = nil
        }

        let existingMarker: Marker?
        if appGroupDefaults.object(forKey: markerDefaultsKey) != nil {
            guard let data = appGroupDefaults.data(forKey: markerDefaultsKey),
                  let marker = try? JSONDecoder().decode(Marker.self, from: data) else {
                throw AppLaunchProfileError.malformedMarker
            }
            existingMarker = marker
        } else {
            existingMarker = nil
        }

        NSLog("Test profile simulator=%@ run=%@ reset=%@ prior=%@", simulatorIdentifier.uuidString, runIdentifier.uuidString, initializationToken?.uuidString ?? "absent", existingMarker?.state.rawValue ?? "absent")
        if let existingMarker {
            guard existingMarker.runIdentifier == runIdentifier else {
                throw AppLaunchProfileError.incompleteAuthorization
            }
            guard existingMarker.simulatorIdentifier == simulatorIdentifier else {
                throw AppLaunchProfileError.simulatorIdentityMismatch
            }
            guard existingMarker.state == .initialized else {
                throw AppLaunchProfileError.previousInitializationIncomplete
            }
            guard let initializationToken,
                  initializationToken != existingMarker.initializationToken else {
                NSLog("Test profile resumed")
                return .isolatedForTesting(simulatorIdentifier: simulatorIdentifier)
            }
        } else if initializationToken == nil {
            throw AppLaunchProfileError.initializationTokenRequired
        }

        guard let initializationToken else {
            throw AppLaunchProfileError.initializationTokenRequired
        }
        try initializeProfile(
            runIdentifier: runIdentifier,
            simulatorIdentifier: simulatorIdentifier,
            initializationToken: initializationToken,
            appGroupDefaults: appGroupDefaults,
            resetUserData: resetUserData
        )
        return .isolatedForTesting(simulatorIdentifier: simulatorIdentifier)
        #else
        throw AppLaunchProfileError.incompleteAuthorization
        #endif
    }

    /// Clears preferences and the test database while preserving the launch-profile marker.
    static func resetApplicationState(
        appGroupDefaults: UserDefaults,
        standardDefaults: UserDefaults,
        standardDomain: String,
        userDataDirectoryURL: URL,
        fileManager: FileManager = .default
    ) throws {
        let directory = userDataDirectoryURL.standardizedFileURL
        guard directory.isFileURL,
              directory.path != "/",
              directory.lastPathComponent == "PikaDex Test Profile Data",
              !standardDomain.isEmpty else {
            throw AppLaunchProfileError.unsafeResetLocation
        }

        if fileManager.fileExists(atPath: directory.path) {
            let values = try directory.resourceValues(forKeys: [.isDirectoryKey, .isSymbolicLinkKey])
            guard values.isDirectory == true, values.isSymbolicLink != true else {
                throw AppLaunchProfileError.unsafeResetLocation
            }
            try fileManager.removeItem(at: directory)
        }

        for key in appGroupDefaults.dictionaryRepresentation().keys where key != markerDefaultsKey {
            appGroupDefaults.removeObject(forKey: key)
        }
        standardDefaults.removePersistentDomain(forName: standardDomain)
        try fileManager.createDirectory(at: directory, withIntermediateDirectories: true)
    }

    struct Marker: Codable, Equatable {
        let runIdentifier: UUID
        let simulatorIdentifier: UUID
        let initializationToken: UUID
        let state: State

        enum State: String, Codable {
            case initializing
            case initialized
        }
    }

    private static func initializeProfile(
        runIdentifier: UUID,
        simulatorIdentifier: UUID,
        initializationToken: UUID,
        appGroupDefaults: UserDefaults,
        resetUserData: () throws -> Void
    ) throws {
        let initializingMarker = Marker(
            runIdentifier: runIdentifier,
            simulatorIdentifier: simulatorIdentifier,
            initializationToken: initializationToken,
            state: .initializing
        )
        let initializingData = try JSONEncoder().encode(initializingMarker)
        appGroupDefaults.set(initializingData, forKey: markerDefaultsKey)
        guard appGroupDefaults.data(forKey: markerDefaultsKey) == initializingData else {
            throw AppLaunchProfileError.initializationControlPersistenceFailed
        }

        do {
            NSLog("Test profile initializing")
            try resetUserData()
        } catch {
            throw AppLaunchProfileError.resetFailed(error)
        }

        guard appGroupDefaults.data(forKey: markerDefaultsKey) == initializingData else {
            throw AppLaunchProfileError.initializationControlRemoved
        }

        let completedMarker = Marker(
            runIdentifier: runIdentifier,
            simulatorIdentifier: simulatorIdentifier,
            initializationToken: initializationToken,
            state: .initialized
        )
        let completedData = try JSONEncoder().encode(completedMarker)
        appGroupDefaults.set(completedData, forKey: markerDefaultsKey)
        guard appGroupDefaults.data(forKey: markerDefaultsKey) == completedData else {
            throw AppLaunchProfileError.initializationControlPersistenceFailed
        }
        NSLog("Test profile initialized")
    }
}

enum AppLaunchProfileError: LocalizedError {

    case incompleteAuthorization
    case invalidInitializationToken
    case initializationTokenRequired
    case malformedMarker
    case simulatorIdentityMismatch
    case previousInitializationIncomplete
    case initializationControlPersistenceFailed
    case initializationControlRemoved
    case unsafeResetLocation
    case resetFailed(Error)

    var errorDescription: String? {
        switch self {
        case .incompleteAuthorization:
            return "The isolated app profile is missing valid simulator authorization."
        case .invalidInitializationToken:
            return "The isolated app profile has an invalid initialization token."
        case .initializationTokenRequired:
            return "A new isolated app profile requires an initialization token."
        case .malformedMarker:
            return "The isolated app profile marker is malformed."
        case .simulatorIdentityMismatch:
            return "The isolated app profile marker belongs to another simulator."
        case .previousInitializationIncomplete:
            return "The previous isolated app profile initialization did not complete."
        case .initializationControlPersistenceFailed:
            return "The isolated app profile control record could not be persisted."
        case .initializationControlRemoved:
            return "The isolated app profile reset removed its control record."
        case .unsafeResetLocation:
            return "The isolated app profile reset location is unsafe."
        case .resetFailed(let error):
            return "The isolated app profile could not reset its data: \(error.localizedDescription)"
        }
    }
}
