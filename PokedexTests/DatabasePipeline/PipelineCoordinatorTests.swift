@testable import DatabasePipelineSupport
import CryptoKit
import CoreData
import PokedexCore
import SQLiteData
import SQLite3
import XCTest

final class PipelineCoordinatorTests: XCTestCase {
    private final class ProcessRunner: PipelineProcessRunning {
        var statuses: [Int32]
        private(set) var invocations = [String]()
        let onRun: ((URL, [String], URL?, [String: String]) throws -> Void)?

        init(
            statuses: [Int32],
            onRun: ((URL, [String], URL?, [String: String]) throws -> Void)? = nil
        ) {
            self.statuses = statuses
            self.onRun = onRun
        }

        func run(
            executable: URL,
            arguments: [String],
            workingDirectory: URL?,
            environment: [String: String]
        ) throws -> Int32 {
            invocations.append(executable.lastPathComponent)
            try onRun?(executable, arguments, workingDirectory, environment)
            return statuses.removeFirst()
        }
    }

    private struct QualifiedCatalogPairFixture {
        let legacy: URL
        let native: URL
        let descriptor: URL
        let pairValidation: URL
        let verificationReport: URL
        let generationID: String
        let inputIdentity: String
    }

    private var fixtureRoot: URL!
    private var root: URL!
    private var crawlersRoot: URL!

    func testProcessRunnerReturnsOrdinaryExitStatus() throws {
        let status = try PipelineProcessRunner().run(
            executable: URL(fileURLWithPath: "/bin/sh"),
            arguments: ["-c", "exit 6"],
            workingDirectory: nil
        )

        XCTAssertEqual(status, 6)
    }

    func testProcessRunnerClassifiesSignalTerminationAsInfrastructure() throws {
        XCTAssertThrowsError(
            try PipelineProcessRunner().run(
                executable: URL(fileURLWithPath: "/bin/sh"),
                arguments: ["-c", "kill -ABRT $$"],
                workingDirectory: nil
            )
        ) { error in
            guard case .infrastructure = error as? PipelineError else {
                return XCTFail("Expected signal termination to remain infrastructure, got \(error)")
            }
        }
    }

    override func setUpWithError() throws {
        fixtureRoot = FileManager.default.temporaryDirectory
            .appendingPathComponent("PikaDex Pipeline Coordinator Tests-\(UUID().uuidString)", isDirectory: true)
        root = fixtureRoot.appendingPathComponent("PikaDex", isDirectory: true)
        crawlersRoot = fixtureRoot.appendingPathComponent("PikaDexCrawlers", isDirectory: true)
        let baselineDirectory = root.appendingPathComponent("Scripts/DataPipeline/PokemonReferenceBaseline")
        try FileManager.default.createDirectory(at: baselineDirectory, withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: root.appendingPathComponent("Scripts"), withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: root.appendingPathComponent("Pokedex.xcodeproj"), withIntermediateDirectories: true)
        try FileManager.default.createDirectory(at: crawlersRoot.appendingPathComponent("Data"), withIntermediateDirectories: true)
        try "{}".write(to: baselineDirectory.appendingPathComponent("manifest.json"), atomically: true, encoding: .utf8)
        try "# fixture verifier\n".write(
            to: root.appendingPathComponent("Scripts/pokemon_reference_verification.py"),
            atomically: true,
            encoding: .utf8
        )
        let networkRunner = root.appendingPathComponent("Scripts/run-with-network-denied")
        try "#!/bin/sh\nexit 0\n".write(to: networkRunner, atomically: true, encoding: .utf8)
        try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: networkRunner.path)
        try "{}".write(to: root.appendingPathComponent("input.json"), atomically: true, encoding: .utf8)
        let manifest = PipelineManifest(
            schemaVersion: 4,
            canonicalSnapshotSchemaVersion: 2,
            sourceInputs: [
                .init(
                    path: "input.json",
                    sha256: try PipelineIO.sha256(of: root.appendingPathComponent("input.json")),
                    format: .json,
                    provenance: "fixture"
                )
            ],
            modelInputs: [],
            acquisitionSteps: [
                .init(
                    identifier: "blocked",
                    script: "Blocked.py",
                    outputs: [],
                    allowedHosts: ["example.invalid"],
                    verified: false,
                    blocker: "not verified"
                )
            ],
            toolchain: .init(xcode: "test", swiftLanguageMode: "5", python: "test", acquisitionRequirements: "requirements.txt")
        )
        try PipelineIO.writeJSON(manifest, to: root.appendingPathComponent(PipelinePath.manifest))
    }

    override func tearDownWithError() throws {
        try? FileManager.default.removeItem(at: fixtureRoot)
    }

    private func makeTools() throws -> URL {
        let tools = root.appendingPathComponent("tools")
        try FileManager.default.createDirectory(at: tools, withIntermediateDirectories: true)
        for name in ["DatabaseLoader", "DatabaseValidator", "DatabasePipeline"] {
            try FileManager.default.createSymbolicLink(
                at: tools.appendingPathComponent(name),
                withDestinationURL: URL(fileURLWithPath: "/usr/bin/true")
            )
        }
        return tools
    }

    private func makeSuccessfulRunner(statuses: [Int32]) -> ProcessRunner {
        ProcessRunner(statuses: statuses) { executable, arguments, _, _ in
            if executable.lastPathComponent == "DatabaseLoader" {
                let candidatePath = try XCTUnwrap(Self.value(after: "--output-database", in: arguments))
                try Self.createCatalogStore(at: URL(fileURLWithPath: candidatePath))
            } else if executable.lastPathComponent == "DatabaseValidator" {
                let reportPath = try XCTUnwrap(Self.value(after: "--report", in: arguments))
                let summaryPath = try XCTUnwrap(Self.value(after: "--summary", in: arguments))
                try Data("{\"databaseRole\":\"candidate\",\"passed\":true,\"snapshotSchemaVersion\":2,\"modelFingerprint\":\"fixture\",\"semanticDigest\":\"fixture\",\"issues\":[],\"rowCounts\":{}}".utf8).write(
                    to: URL(fileURLWithPath: reportPath),
                    options: .atomic
                )
                try "status: passed\n".write(
                    to: URL(fileURLWithPath: summaryPath),
                    atomically: true,
                    encoding: .utf8
                )
            } else if executable.lastPathComponent == "run-with-network-denied" {
                let candidatePath = try XCTUnwrap(Self.value(after: "--legacy-database", in: arguments))
                let outputPath = try XCTUnwrap(Self.value(after: "--output-dir", in: arguments))
                try self.makePairVerificationOutput(
                    legacyDatabase: URL(fileURLWithPath: candidatePath),
                    outputDirectory: URL(fileURLWithPath: outputPath, isDirectory: true)
                )
            }
        }
    }

    private func makePairVerificationOutput(legacyDatabase: URL, outputDirectory: URL) throws {
        let generationID = try Self.legacyStoreUUID(at: legacyDatabase)
        let inputIdentity = String(repeating: "a", count: 64)
        let nativeDatabase = outputDirectory.appendingPathComponent("PokemonReference.sqlite")
        let writer = try DatabaseQueue(path: nativeDatabase.path)
        try NativeCatalogSchema.migrator().migrate(writer)
        try writer.write { db in
            try db.execute(
                sql: "INSERT INTO catalogMetadata VALUES ('PokemonReference', 3, ?, ?, ?)",
                arguments: [NativeCatalogSchema.scope, inputIdentity, generationID]
            )
        }
        try writer.close()

        let legacyData = try Data(contentsOf: legacyDatabase)
        let nativeData = try Data(contentsOf: nativeDatabase)
        let legacyDigest = Self.sha256(legacyData)
        let nativeDigest = Self.sha256(nativeData)
        let descriptor: [String: Any] = [
            "format": "PokedexCatalogPair",
            "schemaVersion": 1,
            "generationID": generationID,
            "inputIdentity": inputIdentity,
            "artifacts": [
                "legacy": [
                    "fileName": "Pokedex.sqlite",
                    "format": "CoreData",
                    "sha256": legacyDigest,
                    "bytes": legacyData.count,
                    "generationID": generationID
                ],
                "native": [
                    "fileName": "PokemonReference.sqlite",
                    "format": "PokemonReference",
                    "schemaVersion": 3,
                    "scope": NativeCatalogSchema.scope,
                    "sha256": nativeDigest,
                    "bytes": nativeData.count,
                    "generationID": generationID
                ]
            ]
        ]
        let descriptorData = try Self.canonicalJSON(descriptor)
        let descriptorURL = outputDirectory.appendingPathComponent("CatalogPair.json")
        try descriptorData.write(to: descriptorURL, options: .atomic)

        let validationInputs: [String: Any] = [
            "legacy": ["fixture": "legacy-validation"],
            "native": ["fixture": "native-validation"]
        ]
        let report: [String: Any] = [
            "passed": true,
            "catalogPair": [
                "generationID": generationID,
                "inputIdentity": inputIdentity,
                "descriptorSha256": Self.sha256(descriptorData)
            ],
            "pairValidationInputs": validationInputs
        ]
        let reportData = try Self.canonicalJSON(report)
        try reportData.write(to: outputDirectory.appendingPathComponent("verification.json"), options: .atomic)

        let pairValidation: [String: Any] = [
            "schemaVersion": 1,
            "status": "passed",
            "generationID": generationID,
            "inputIdentity": inputIdentity,
            "pairDescriptorSha256": Self.sha256(descriptorData),
            "legacyValidationSha256": Self.sha256(try Self.canonicalJSON(validationInputs["legacy"]!)),
            "nativeValidationSha256": Self.sha256(try Self.canonicalJSON(validationInputs["native"]!)),
            "semanticReportSha256": Self.sha256(reportData)
        ]
        try Self.canonicalJSON(pairValidation).write(
            to: outputDirectory.appendingPathComponent("pair-validation.json"),
            options: .atomic
        )
    }

    private func makeQualifiedPairFixture(named name: String) throws -> QualifiedCatalogPairFixture {
        let directory = root.appendingPathComponent(name, isDirectory: true)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: true)
        let legacy = directory.appendingPathComponent("Pokedex.sqlite")
        try Self.createCatalogStore(at: legacy)
        try makePairVerificationOutput(legacyDatabase: legacy, outputDirectory: directory)
        let descriptor = directory.appendingPathComponent("CatalogPair.json")
        let manifest = try JSONDecoder().decode(CatalogPairManifest.self, from: Data(contentsOf: descriptor))
        return QualifiedCatalogPairFixture(
            legacy: legacy,
            native: directory.appendingPathComponent("PokemonReference.sqlite"),
            descriptor: descriptor,
            pairValidation: directory.appendingPathComponent("pair-validation.json"),
            verificationReport: directory.appendingPathComponent("verification.json"),
            generationID: manifest.generationID,
            inputIdentity: manifest.inputIdentity
        )
    }

    private func install(pair: QualifiedCatalogPairFixture, into resourceDirectory: URL) throws {
        _ = try DatabaseInstaller.installPair(
            candidate: pair.legacy,
            nativeCandidate: pair.native,
            pairDescriptor: pair.descriptor,
            pairValidation: pair.pairValidation,
            verificationReport: pair.verificationReport,
            resourceDirectory: resourceDirectory
        )
    }

    private static func packagedPairBytes(at directory: URL) throws -> [String: Data] {
        try Dictionary(uniqueKeysWithValues: ["Pokedex.sqlite", "PokemonReference.sqlite", "CatalogPair.json"].map { name in
            (name, try Data(contentsOf: directory.appendingPathComponent(name)))
        })
    }

    private static func pairGenerationID(at descriptor: URL) throws -> String {
        try JSONDecoder().decode(CatalogPairManifest.self, from: Data(contentsOf: descriptor)).generationID
    }

    private static func legacyStoreUUID(at database: URL) throws -> String {
        let metadata = try NSPersistentStoreCoordinator.metadataForPersistentStore(
            ofType: NSSQLiteStoreType,
            at: database,
            options: [NSReadOnlyPersistentStoreOption: true]
        )
        return try XCTUnwrap(metadata[NSStoreUUIDKey] as? String)
    }

    private static func canonicalJSON(_ value: Any) throws -> Data {
        try JSONSerialization.data(withJSONObject: value, options: [.sortedKeys, .withoutEscapingSlashes])
    }

    private static func sha256(_ data: Data) -> String {
        SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
    }

    private func parseOptions(
        _ arguments: [String],
        currentDirectory: URL
    ) throws -> DatabasePipelineOptions {
        try DatabasePipelineOptions.parse(
            arguments + ["--crawlers-root", crawlersRoot.path],
            currentDirectory: currentDirectory,
            environment: [:]
        )
    }

    private static func value(after flag: String, in arguments: [String]) -> String? {
        guard let index = arguments.firstIndex(of: flag), arguments.indices.contains(index + 1) else {
            return nil
        }
        return arguments[index + 1]
    }

    private static func createCatalogStore(at url: URL) throws {
        try FileManager.default.createDirectory(at: url.deletingLastPathComponent(), withIntermediateDirectories: true)
        let modelURL = try XCTUnwrap(Bundle.pokedexCore.url(forResource: "Pokedex", withExtension: "momd"))
        let model = try XCTUnwrap(NSManagedObjectModel(contentsOf: modelURL))
        let coordinator = NSPersistentStoreCoordinator(managedObjectModel: model)
        let store = try coordinator.addPersistentStore(
            ofType: NSSQLiteStoreType, configurationName: nil, at: url,
            options: [NSSQLitePragmasOption: ["journal_mode": "DELETE"]]
        )
        let context = NSManagedObjectContext(concurrencyType: .privateQueueConcurrencyType)
        context.persistentStoreCoordinator = coordinator
        try context.performAndWait {
            let ability = NSEntityDescription.insertNewObject(forEntityName: "StoredAbility", into: context)
            ability.setValue("fixture", forKey: "z_canonicalName")
            try context.save()
            context.reset()
        }
        try coordinator.remove(store)
    }

    private static func createSQLiteDatabase(
        at url: URL,
        sql: String = "CREATE TABLE sample (value TEXT); INSERT INTO sample VALUES ('candidate');"
    ) throws {
        try FileManager.default.createDirectory(
            at: url.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        var database: OpaquePointer?
        let openStatus = sqlite3_open_v2(
            url.path,
            &database,
            SQLITE_OPEN_CREATE | SQLITE_OPEN_READWRITE | SQLITE_OPEN_FULLMUTEX,
            nil
        )
        guard openStatus == SQLITE_OK, let database else {
            let message = database.map { String(cString: sqlite3_errmsg($0)) } ?? "could not allocate connection"
            if let database { sqlite3_close_v2(database) }
            throw NSError(domain: "PipelineCoordinatorTests.SQLite", code: Int(openStatus), userInfo: [
                NSLocalizedDescriptionKey: message
            ])
        }
        defer { sqlite3_close_v2(database) }
        let sqlStatus = sqlite3_exec(
            database,
            sql,
            nil,
            nil,
            nil
        )
        guard sqlStatus == SQLITE_OK else {
            throw NSError(
                domain: "PipelineCoordinatorTests.SQLite",
                code: Int(sqlStatus),
                userInfo: [NSLocalizedDescriptionKey: String(cString: sqlite3_errmsg(database))]
            )
        }
    }

    func testVerifyNeverInvokesAcquisitionAndPropagatesGenerationFailure() throws {
        let tools = root.appendingPathComponent("tools")
        try FileManager.default.createDirectory(at: tools, withIntermediateDirectories: true)
        for name in ["DatabaseLoader", "DatabaseValidator"] {
            try FileManager.default.createSymbolicLink(
                at: tools.appendingPathComponent(name),
                withDestinationURL: URL(fileURLWithPath: "/usr/bin/true")
            )
        }
        let runner = ProcessRunner(statuses: [3])
        let options = try parseOptions(
            ["verify", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )

        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: tools).run(options)) {
            XCTAssertEqual(($0 as? PipelineError)?.exitCode, 3)
        }
        XCTAssertEqual(runner.invocations, ["DatabaseLoader"])
    }

    func testVerifyDoesNotNeedOrInstallAnExistingDatabase() throws {
        let options = try parseOptions(
            ["verify", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )
        let runner = makeSuccessfulRunner(statuses: [0, 0])

        XCTAssertNoThrow(try PipelineCoordinator(processRunner: runner, toolDirectory: try makeTools()).run(options))
        XCTAssertTrue(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("build/output/candidate/Pokedex.sqlite").path
        ))
        XCTAssertFalse(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("Modules/PokedexCore/Resources/Database/Pokedex.sqlite").path
        ))
    }

    func testCachedCandidateValidationRunsCurrentPreflightAndValidatorWithoutLoader() throws {
        let database = root.appendingPathComponent("cached/Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        let originalBytes = try Data(contentsOf: database)
        let tools = try makeTools()
        let runner = makeSuccessfulRunner(statuses: [0])
        let output = root.appendingPathComponent("build/cached-validation", isDirectory: true)
        let options = try parseOptions(
            [
                "validate-cached",
                "--database", database.path,
                "--output-dir", output.path,
                "--repository-root", root.path,
            ],
            currentDirectory: root
        )

        try PipelineCoordinator(processRunner: runner, toolDirectory: tools).run(options)

        XCTAssertEqual(runner.invocations, ["DatabaseValidator"])
        XCTAssertEqual(try Data(contentsOf: database), originalBytes)
        XCTAssertTrue(FileManager.default.fileExists(atPath: output.appendingPathComponent("reports/preflight.json").path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: output.appendingPathComponent("reports/validation.json").path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: output.appendingPathComponent("reports/cache-candidate-validation.json").path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: URL(fileURLWithPath: database.path + "-wal").path))
    }

    func testCachedCandidateRejectsSidecarsBeforeDatabaseValidation() throws {
        let database = root.appendingPathComponent("cached/Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        try Data("unexpected WAL".utf8).write(to: URL(fileURLWithPath: database.path + "-wal"))
        let tools = try makeTools()
        let runner = makeSuccessfulRunner(statuses: [0])
        let options = try parseOptions(
            ["validate-cached", "--database", database.path, "--output-dir", root.appendingPathComponent("build/sidecar").path, "--repository-root", root.path],
            currentDirectory: root
        )

        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: tools).run(options)) { error in
            guard case .candidateRejected = error as? PipelineError else {
                return XCTFail("Expected typed cached-candidate rejection, got \(error)")
            }
        }
        XCTAssertTrue(runner.invocations.isEmpty)
    }

    func testCachedCandidateRejectsCorruptSQLiteBytes() throws {
        let database = root.appendingPathComponent("cached/Pokedex.sqlite")
        try FileManager.default.createDirectory(at: database.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("not a SQLite database".utf8).write(to: database)
        let tools = try makeTools()
        let runner = ProcessRunner(statuses: [6])
        let options = try parseOptions(
            ["validate-cached", "--database", database.path, "--output-dir", root.appendingPathComponent("build/corrupt").path, "--repository-root", root.path],
            currentDirectory: root
        )

        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: tools).run(options)) { error in
            guard case .candidateRejected = error as? PipelineError else {
                return XCTFail("Expected typed cached-candidate rejection, got \(error)")
            }
        }
        XCTAssertEqual(runner.invocations, ["DatabaseValidator"])
    }

    func testCachedSQLiteIntegrityReportsCorruptCandidateSeparately() throws {
        let database = root.appendingPathComponent("cached/corrupt.sqlite")
        try FileManager.default.createDirectory(at: database.deletingLastPathComponent(), withIntermediateDirectories: true)
        try Data("not a SQLite database".utf8).write(to: database)

        XCTAssertThrowsError(try SQLiteDatabase.verifyIntegrity(at: database, cacheCandidate: true)) { error in
            guard case .candidateRejected = error as? PipelineError else {
                return XCTFail("Expected corrupt SQLite bytes to be a candidate rejection, got \(error)")
            }
        }
    }

    func testCachedSQLiteOpenFailureRemainsInfrastructureFailure() throws {
        let database = root.appendingPathComponent("missing.sqlite")

        XCTAssertThrowsError(try SQLiteDatabase.verifyIntegrity(at: database, cacheCandidate: true)) { error in
            guard case .infrastructure = error as? PipelineError else {
                return XCTFail("Expected SQLite open failure to remain infrastructure, got \(error)")
            }
        }
    }

    func testCachedCandidatePathInspectionFailureIsInfrastructure() throws {
        let parentFile = root.appendingPathComponent("not-a-directory")
        try Data("file".utf8).write(to: parentFile)
        let candidate = parentFile.appendingPathComponent("Pokedex.sqlite")

        XCTAssertThrowsError(try SQLiteFileAccess.itemType(at: candidate, cacheCandidate: true)) { error in
            guard let pipelineError = error as? PipelineError else {
                return XCTFail("Unexpected error type: \(error)")
            }
            guard case .infrastructure = pipelineError else {
                return XCTFail("Expected infrastructure failure, got \(pipelineError)")
            }
        }
        XCTAssertThrowsError(try SQLiteFileAccess.itemType(at: candidate)) { error in
            guard let pipelineError = error as? PipelineError else {
                return XCTFail("Unexpected error type: \(error)")
            }
            guard case .generation = pipelineError else {
                return XCTFail("Expected existing generation failure, got \(pipelineError)")
            }
        }
    }

    func testCachedCandidateSourceDriftRemainsAHardFailure() throws {
        let database = root.appendingPathComponent("cached/Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        try "changed input".write(to: root.appendingPathComponent("input.json"), atomically: true, encoding: .utf8)
        let tools = try makeTools()
        let runner = makeSuccessfulRunner(statuses: [0])
        let options = try parseOptions(
            ["validate-cached", "--database", database.path, "--output-dir", root.appendingPathComponent("build/drift").path, "--repository-root", root.path],
            currentDirectory: root
        )

        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: tools).run(options)) { error in
            guard case .inputDrift = error as? PipelineError else {
                return XCTFail("Expected hard input-drift failure, got \(error)")
            }
        }
        XCTAssertTrue(runner.invocations.isEmpty)
    }

    func testCachedValidatorInfrastructureFailureIsNotRecoverableRejection() throws {
        let database = root.appendingPathComponent("cached/Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        let tools = try makeTools()
        let runner = ProcessRunner(statuses: [7])
        let options = try parseOptions(
            ["validate-cached", "--database", database.path, "--output-dir", root.appendingPathComponent("build/validator-failure").path, "--repository-root", root.path],
            currentDirectory: root
        )

        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: tools).run(options)) { error in
            guard case .infrastructure = error as? PipelineError else {
                return XCTFail("Expected hard validator infrastructure failure, got \(error)")
            }
        }
        XCTAssertEqual(runner.invocations, ["DatabaseValidator"])
    }

    func testCachedValidatorMutationIsRejectedInsteadOfBlessed() throws {
        let database = root.appendingPathComponent("cached/Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        let tools = try makeTools()
        let runner = ProcessRunner(statuses: [0]) { executable, arguments, _, _ in
            guard executable.lastPathComponent == "DatabaseValidator" else { return }
            let reportPath = try XCTUnwrap(Self.value(after: "--report", in: arguments))
            let summaryPath = try XCTUnwrap(Self.value(after: "--summary", in: arguments))
            try Data("{\"databaseRole\":\"candidate\",\"passed\":true,\"snapshotSchemaVersion\":2,\"modelFingerprint\":\"fixture\",\"semanticDigest\":\"fixture\",\"issues\":[],\"rowCounts\":{}}".utf8).write(to: URL(fileURLWithPath: reportPath), options: .atomic)
            try "status: passed\n".write(to: URL(fileURLWithPath: summaryPath), atomically: true, encoding: .utf8)
            let handle = try FileHandle(forWritingTo: database)
            try handle.seekToEnd()
            try handle.write(contentsOf: Data("changed".utf8))
            try handle.close()
        }
        let options = try parseOptions(
            ["validate-cached", "--database", database.path, "--output-dir", root.appendingPathComponent("build/mutated").path, "--repository-root", root.path],
            currentDirectory: root
        )

        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: tools).run(options)) { error in
            guard case .candidateRejected = error as? PipelineError else {
                return XCTFail("Expected mutation rejection, got \(error)")
            }
        }
    }

    func testVerifyRejectsNonzeroValidatorStatusEvenWhenReportsExist() throws {
        let options = try parseOptions(
            ["verify", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )
        let runner = makeSuccessfulRunner(statuses: [0, 7])

        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: try makeTools()).run(options)) {
            XCTAssertTrue(($0 as? PipelineError)?.description.contains("DatabaseValidator exited with status 7") == true)
        }
    }

    func testGenerateBuildsAndInstallsAValidatedDatabase() throws {
        let options = try? parseOptions(
            ["generate", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )
        XCTAssertNotNil(options, "generate must be an accepted pipeline command")
        guard let options else { return }

        let runner = makeSuccessfulRunner(statuses: [0, 0, 0])
        try PipelineCoordinator(processRunner: runner, toolDirectory: try makeTools()).run(options)

        let installed = root.appendingPathComponent("Modules/PokedexCore/Resources/Database/Pokedex.sqlite")
        let native = root.appendingPathComponent("Modules/PokedexCore/Resources/Database/PokemonReference.sqlite")
        let descriptor = root.appendingPathComponent("Modules/PokedexCore/Resources/Database/CatalogPair.json")
        XCTAssertTrue(FileManager.default.fileExists(atPath: installed.path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: native.path))
        XCTAssertTrue(FileManager.default.fileExists(atPath: descriptor.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: URL(fileURLWithPath: installed.path + "-wal").path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: URL(fileURLWithPath: installed.path + "-shm").path))
        let reader = try NativeCatalogReader.openPair(at: descriptor.deletingLastPathComponent())
        try reader.close()
        XCTAssertEqual(runner.invocations, ["DatabaseLoader", "DatabaseValidator", "run-with-network-denied"])
    }

    func testGenerationFailurePreservesExistingDatabaseAndSidecars() throws {
        let resourceDirectory = root.appendingPathComponent("Modules/PokedexCore/Resources/Database")
        try FileManager.default.createDirectory(at: resourceDirectory, withIntermediateDirectories: true)
        let database = resourceDirectory.appendingPathComponent("Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        let wal = URL(fileURLWithPath: database.path + "-wal")
        let shm = URL(fileURLWithPath: database.path + "-shm")
        try Data("old wal".utf8).write(to: wal)
        try Data("old shm".utf8).write(to: shm)
        let originalDatabase = try Data(contentsOf: database)
        let originalWAL = try Data(contentsOf: wal)
        let originalSHM = try Data(contentsOf: shm)
        let options = try? parseOptions(
            ["generate", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )
        XCTAssertNotNil(options, "generate must be an accepted pipeline command")
        guard let options else { return }

        let runner = makeSuccessfulRunner(statuses: [6])
        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: try makeTools()).run(options))

        XCTAssertEqual(try Data(contentsOf: database), originalDatabase)
        XCTAssertEqual(try Data(contentsOf: wal), originalWAL)
        XCTAssertEqual(try Data(contentsOf: shm), originalSHM)
    }

    func testValidationFailurePreservesExistingDatabaseAndSidecars() throws {
        let resourceDirectory = root.appendingPathComponent("Modules/PokedexCore/Resources/Database")
        try FileManager.default.createDirectory(at: resourceDirectory, withIntermediateDirectories: true)
        let database = resourceDirectory.appendingPathComponent("Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        let wal = URL(fileURLWithPath: database.path + "-wal")
        let shm = URL(fileURLWithPath: database.path + "-shm")
        try Data("old wal".utf8).write(to: wal)
        try Data("old shm".utf8).write(to: shm)
        let originalDatabase = try Data(contentsOf: database)
        let originalWAL = try Data(contentsOf: wal)
        let originalSHM = try Data(contentsOf: shm)
        let options = try? parseOptions(
            ["generate", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )
        XCTAssertNotNil(options, "generate must be an accepted pipeline command")
        guard let options else { return }

        let runner = makeSuccessfulRunner(statuses: [0, 7])
        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: try makeTools()).run(options)) {
            XCTAssertTrue(($0 as? PipelineError)?.description.contains("DatabaseValidator exited with status 7") == true)
        }

        XCTAssertEqual(try Data(contentsOf: database), originalDatabase)
        XCTAssertEqual(try Data(contentsOf: wal), originalWAL)
        XCTAssertEqual(try Data(contentsOf: shm), originalSHM)
    }

    func testValidatedCandidateReplacesDatabaseAndSidecarsAsASet() throws {
        let resourceDirectory = root.appendingPathComponent("Modules/PokedexCore/Resources/Database")
        try FileManager.default.createDirectory(at: resourceDirectory, withIntermediateDirectories: true)
        let database = resourceDirectory.appendingPathComponent("Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        let wal = URL(fileURLWithPath: database.path + "-wal")
        let shm = URL(fileURLWithPath: database.path + "-shm")
        try Data("old wal".utf8).write(to: wal)
        try Data("old shm".utf8).write(to: shm)
        let originalDatabase = try Data(contentsOf: database)
        let originalWAL = try Data(contentsOf: wal)
        let originalSHM = try Data(contentsOf: shm)
        let options = try? parseOptions(
            ["generate", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )
        XCTAssertNotNil(options, "generate must be an accepted pipeline command")
        guard let options else { return }

        let runner = ProcessRunner(statuses: [0, 0, 0]) { executable, arguments, _, _ in
            if executable.lastPathComponent == "DatabaseLoader" {
                let candidatePath = try XCTUnwrap(Self.value(after: "--output-database", in: arguments))
                try Self.createCatalogStore(at: URL(fileURLWithPath: candidatePath))
            } else if executable.lastPathComponent == "DatabaseValidator" {
                XCTAssertEqual(try Data(contentsOf: database), originalDatabase)
                XCTAssertEqual(try Data(contentsOf: wal), originalWAL)
                XCTAssertEqual(try Data(contentsOf: shm), originalSHM)
                let reportPath = try XCTUnwrap(Self.value(after: "--report", in: arguments))
                let summaryPath = try XCTUnwrap(Self.value(after: "--summary", in: arguments))
                try Data("{\"status\":\"passed\"}".utf8).write(to: URL(fileURLWithPath: reportPath), options: .atomic)
                try "status: passed\\n".write(to: URL(fileURLWithPath: summaryPath), atomically: true, encoding: .utf8)
            } else if executable.lastPathComponent == "run-with-network-denied" {
                let candidatePath = try XCTUnwrap(Self.value(after: "--legacy-database", in: arguments))
                let outputPath = try XCTUnwrap(Self.value(after: "--output-dir", in: arguments))
                try self.makePairVerificationOutput(
                    legacyDatabase: URL(fileURLWithPath: candidatePath),
                    outputDirectory: URL(fileURLWithPath: outputPath, isDirectory: true)
                )
            }
        }

        try PipelineCoordinator(processRunner: runner, toolDirectory: try makeTools()).run(options)

        let backupDirectory = try XCTUnwrap(
            FileManager.default.contentsOfDirectory(
                at: resourceDirectory.deletingLastPathComponent(),
                includingPropertiesForKeys: nil
            ).first { $0.lastPathComponent.hasPrefix(".Database.install-") }
        )
        XCTAssertEqual(try Data(contentsOf: backupDirectory.appendingPathComponent("Pokedex.sqlite")), originalDatabase)
        XCTAssertEqual(try Data(contentsOf: backupDirectory.appendingPathComponent("Pokedex.sqlite-wal")), originalWAL)
        XCTAssertEqual(try Data(contentsOf: backupDirectory.appendingPathComponent("Pokedex.sqlite-shm")), originalSHM)
        XCTAssertFalse(FileManager.default.fileExists(atPath: wal.path))
        XCTAssertFalse(FileManager.default.fileExists(atPath: shm.path))
        XCTAssertNoThrow(try SQLiteDatabase.verifyIntegrity(at: database))
    }

    func testPrepareForInstallationRemovesClosedOrphanedSHMSidecar() throws {
        let candidate = root.appendingPathComponent("candidate/Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: candidate)
        let shm = URL(fileURLWithPath: candidate.path + "-shm")
        try Data(repeating: 0, count: 32_768).write(to: shm)

        XCTAssertNoThrow(try SQLiteDatabase.prepareForInstallation(at: candidate))
        XCTAssertFalse(FileManager.default.fileExists(atPath: shm.path))
        XCTAssertNoThrow(try SQLiteDatabase.verifyIntegrity(at: candidate))
    }

    func testPrepareForInstallationRefusesOpenCandidateAndPreservesSHMSidecar() throws {
        let candidate = root.appendingPathComponent("candidate/Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: candidate)
        let shm = URL(fileURLWithPath: candidate.path + "-shm")
        let originalSHM = Data(repeating: 7, count: 32_768)
        try originalSHM.write(to: shm)

        var handle: OpaquePointer?
        XCTAssertEqual(
            sqlite3_open_v2(candidate.path, &handle, SQLITE_OPEN_READONLY | SQLITE_OPEN_FULLMUTEX, nil),
            SQLITE_OK
        )
        defer { if let handle { sqlite3_close(handle) } }

        XCTAssertThrowsError(try SQLiteDatabase.prepareForInstallation(at: candidate)) {
            XCTAssertTrue(String(describing: $0).localizedCaseInsensitiveContains("open"))
        }
        XCTAssertEqual(try Data(contentsOf: shm), originalSHM)
    }

    func testGenerateRejectsInvalidSQLiteBeforeValidationOrInstall() throws {
        let options = try parseOptions(
            ["generate", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )
        let runner = ProcessRunner(statuses: [0, 0]) { executable, arguments, _, _ in
            if executable.lastPathComponent == "DatabaseLoader" {
                let candidatePath = try XCTUnwrap(Self.value(after: "--output-database", in: arguments))
                try Data("not a SQLite database".utf8).write(to: URL(fileURLWithPath: candidatePath))
            } else {
                XCTFail("An invalid SQLite candidate must fail before DatabaseValidator runs")
            }
        }

        XCTAssertThrowsError(try PipelineCoordinator(processRunner: runner, toolDirectory: try makeTools()).run(options))
        XCTAssertEqual(runner.invocations, ["DatabaseLoader"])
        XCTAssertFalse(FileManager.default.fileExists(
            atPath: root.appendingPathComponent("Modules/PokedexCore/Resources/Database/Pokedex.sqlite").path
        ))
    }

    func testGenerateRefusesAnOpenExistingStoreWithoutChangingItsFiles() throws {
        let resourceDirectory = root.appendingPathComponent("Modules/PokedexCore/Resources/Database")
        try FileManager.default.createDirectory(at: resourceDirectory, withIntermediateDirectories: true)
        let database = resourceDirectory.appendingPathComponent("Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        let wal = URL(fileURLWithPath: database.path + "-wal")
        let shm = URL(fileURLWithPath: database.path + "-shm")
        try Data("old wal".utf8).write(to: wal)
        try Data("old shm".utf8).write(to: shm)
        let originalDatabase = try Data(contentsOf: database)
        let originalWAL = try Data(contentsOf: wal)
        let originalSHM = try Data(contentsOf: shm)
        var handle: OpaquePointer?
        XCTAssertEqual(sqlite3_open_v2(database.path, &handle, SQLITE_OPEN_READONLY | SQLITE_OPEN_FULLMUTEX, nil), SQLITE_OK)
        defer { if let handle { sqlite3_close(handle) } }

        let options = try parseOptions(
            ["generate", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            currentDirectory: root
        )
        XCTAssertThrowsError(try PipelineCoordinator(processRunner: makeSuccessfulRunner(statuses: [0, 0, 0]), toolDirectory: try makeTools()).run(options)) {
            XCTAssertTrue(($0 as? PipelineError)?.description.contains("open") == true)
        }
        XCTAssertEqual(try Data(contentsOf: database), originalDatabase)
        XCTAssertEqual(try Data(contentsOf: wal), originalWAL)
        XCTAssertEqual(try Data(contentsOf: shm), originalSHM)
    }

    func testInstallerRejectsScopedCatalogRenamedPokedexAndPreservesExistingStore() throws {
        let resource = root.appendingPathComponent("Modules/PokedexCore/Resources/Database")
        let installed = resource.appendingPathComponent("Pokedex.sqlite")
        try Self.createCatalogStore(at: installed)
        let original = try Data(contentsOf: installed)
        let candidate = root.appendingPathComponent("native/Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: candidate, sql: """
            CREATE TABLE catalogMetadata(format TEXT, version INTEGER, scope TEXT);
            INSERT INTO catalogMetadata VALUES ('PokemonReference', 1, 'dataset,pokemon,formsAndStats,pokedexNumbers,abilities');
            """)
        let scoped = try Data(contentsOf: candidate)
        XCTAssertThrowsError(try DatabaseInstaller.install(candidate: candidate, resourceDirectory: resource))
        XCTAssertEqual(try Data(contentsOf: installed), original)
        XCTAssertEqual(try Data(contentsOf: candidate), scoped)
        XCTAssertEqual(try FileManager.default.contentsOfDirectory(atPath: resource.path), ["Pokedex.sqlite"])
    }

    func testDatabaseInstallerRollsBackAfterInterruptionFollowingExchange() throws {
        let resourceDirectory = root.appendingPathComponent("Modules/PokedexCore/Resources/Database")
        try FileManager.default.createDirectory(at: resourceDirectory, withIntermediateDirectories: true)
        let database = resourceDirectory.appendingPathComponent("Pokedex.sqlite")
        try Self.createSQLiteDatabase(at: database)
        let wal = URL(fileURLWithPath: database.path + "-wal")
        let shm = URL(fileURLWithPath: database.path + "-shm")
        try Data("old wal".utf8).write(to: wal)
        try Data("old shm".utf8).write(to: shm)
        let originalDatabase = try Data(contentsOf: database)
        let originalWAL = try Data(contentsOf: wal)
        let originalSHM = try Data(contentsOf: shm)
        let candidate = root.appendingPathComponent("candidate/Pokedex.sqlite")
        try Self.createCatalogStore(at: candidate)

        var reachedExchange = false
        XCTAssertThrowsError(try DatabaseInstaller.install(
            candidate: candidate,
            resourceDirectory: resourceDirectory,
            afterExchange: { _ in
                reachedExchange = true
                throw PipelineError.generation("simulated interruption")
            }
        ))
        XCTAssertTrue(reachedExchange)
        XCTAssertEqual(try Data(contentsOf: database), originalDatabase)
        XCTAssertEqual(try Data(contentsOf: wal), originalWAL)
        XCTAssertEqual(try Data(contentsOf: shm), originalSHM)
    }

    func testPairInstallerRejectsCrossedValidPairsAndRollsBackInterruption() throws {
        let first = try makeQualifiedPairFixture(named: "first-pair")
        let second = try makeQualifiedPairFixture(named: "second-pair")
        XCTAssertEqual(first.inputIdentity, second.inputIdentity)
        XCTAssertNotEqual(first.generationID, second.generationID)

        for pair in [first, second] {
            let reader = try NativeCatalogReader.openPair(
                legacyURL: pair.legacy,
                nativeURL: pair.native,
                descriptorURL: pair.descriptor
            )
            try reader.close()
        }

        let resourceDirectory = root.appendingPathComponent("Modules/PokedexCore/Resources/Database")
        try install(pair: first, into: resourceDirectory)
        try install(pair: second, into: resourceDirectory)
        let secondArtifacts = try Self.packagedPairBytes(at: resourceDirectory)
        XCTAssertEqual(
            try Self.pairGenerationID(at: resourceDirectory.appendingPathComponent("CatalogPair.json")),
            second.generationID
        )

        XCTAssertThrowsError(try DatabaseInstaller.installPair(
            candidate: first.legacy,
            nativeCandidate: second.native,
            pairDescriptor: second.descriptor,
            pairValidation: second.pairValidation,
            verificationReport: second.verificationReport,
            resourceDirectory: resourceDirectory
        ))
        XCTAssertEqual(try Self.packagedPairBytes(at: resourceDirectory), secondArtifacts)

        var reachedInterruption = false
        XCTAssertThrowsError(try DatabaseInstaller.installPair(
            candidate: first.legacy,
            nativeCandidate: first.native,
            pairDescriptor: first.descriptor,
            pairValidation: first.pairValidation,
            verificationReport: first.verificationReport,
            resourceDirectory: resourceDirectory,
            afterExchange: { _ in
                reachedInterruption = true
                throw PipelineError.generation("controlled pair-promotion interruption")
            }
        ))
        XCTAssertTrue(reachedInterruption)
        XCTAssertEqual(try Self.packagedPairBytes(at: resourceDirectory), secondArtifacts)
        XCTAssertEqual(
            try Self.pairGenerationID(at: resourceDirectory.appendingPathComponent("CatalogPair.json")),
            second.generationID
        )
    }

    func testAcquisitionRequiresNetworkAndIndividualVerification() throws {
        let coordinator = PipelineCoordinator(processRunner: ProcessRunner(statuses: []), toolDirectory: root)
        for arguments in [
            ["acquire", "--crawler", "blocked", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path],
            ["acquire", "--crawler", "blocked", "--network", "--repository-root", root.path, "--output-dir", root.appendingPathComponent("build/output").path]
        ] {
            let options = try parseOptions(arguments, currentDirectory: root)
            XCTAssertThrowsError(try coordinator.run(options)) {
                XCTAssertEqual(($0 as? PipelineError)?.exitCode, 2)
            }
        }
    }

    func testVerifiedAcquisitionRemainsStagedAndReportsManualNumbersRequirement() throws {
        let crawlerSource = crawlersRoot.appendingPathComponent("Allowed.py")
        try FileManager.default.createDirectory(
            at: crawlerSource.deletingLastPathComponent(),
            withIntermediateDirectories: true
        )
        try "# fixture\n".write(to: crawlerSource, atomically: true, encoding: .utf8)
        let inputURL = root.appendingPathComponent("input.json")
        let manifest = PipelineManifest(
            schemaVersion: 4,
            canonicalSnapshotSchemaVersion: 2,
            sourceInputs: [
                .init(
                    path: "input.json",
                    sha256: try PipelineIO.sha256(of: inputURL),
                    format: .json,
                    provenance: "reviewed fixture"
                )
            ],
            modelInputs: [],
            acquisitionSteps: [
                .init(
                    identifier: "allowed",
                    script: "Allowed.py",
                    outputs: ["Data/output.json"],
                    allowedHosts: ["example.invalid"],
                    verified: true,
                    blocker: nil
                )
            ],
            toolchain: .init(
                xcode: "test",
                swiftLanguageMode: "5",
                python: "test",
                acquisitionRequirements: "requirements.txt"
            )
        )
        try PipelineIO.writeJSON(manifest, to: root.appendingPathComponent(PipelinePath.manifest))

        let runner = ProcessRunner(statuses: [0]) { _, _, workingDirectory, _ in
            XCTAssertTrue(FileManager.default.fileExists(atPath: workingDirectory!.appendingPathComponent("Allowed.py").path))
            let stagedOutput = workingDirectory!.appendingPathComponent("Data/output.json")
            try FileManager.default.createDirectory(
                at: stagedOutput.deletingLastPathComponent(),
                withIntermediateDirectories: true
            )
            try "{}".write(to: stagedOutput, atomically: true, encoding: .utf8)
        }
        let output = root.appendingPathComponent("build/output")
        let options = try parseOptions(
            [
                "acquire", "--crawler", "allowed", "--network",
                "--repository-root", root.path,
                "--output-dir", output.path
            ],
            currentDirectory: root
        )
        try PipelineCoordinator(processRunner: runner, toolDirectory: root).run(options)

        let reportURL = output.appendingPathComponent("acquisition/allowed/acquisition.json")
        let report = try JSONDecoder().decode(AcquisitionReport.self, from: Data(contentsOf: reportURL))
        XCTAssertEqual(report.status, "staged")
        XCTAssertTrue(report.requiredNextStep.contains("Manual reconciliation"))
        XCTAssertFalse(FileManager.default.fileExists(atPath: root.appendingPathComponent("Crawlers/Data/output.json").path))
    }
}
