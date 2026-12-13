import DatabasePipelineSupport
import CoreData
import Foundation
import PokedexCore

/// Private stages of verify-pokemon-reference run in separate processes so that
/// native generation does not retain the full legacy snapshot in memory.
private func runReferenceStage(_ arguments: [String]) throws {
    let inspect = arguments[0] == "inspect-legacy-reference"
    let verifyExistingNative = arguments[0] == "verify-native-reference"
    guard arguments.count == (inspect ? 5 : 7) else {
        throw PipelineError.usage("Invalid arguments for reference verification stage")
    }
    let repo = URL(fileURLWithPath: arguments[1], isDirectory: true)
    let crawlers = URL(fileURLWithPath: arguments[2], isDirectory: true)
    let legacy = URL(fileURLWithPath: arguments[3])
    let work = URL(fileURLWithPath: arguments[4], isDirectory: true)
    try PipelinePath.validateDerivedOutputRoot(work, repositoryRoot: repo)
    try PipelinePath.validateCrawlerRoot(crawlers, repositoryRoot: repo, outputRoot: work)
    let inputs = work.appendingPathComponent("normalized-inputs", isDirectory: true)
    if inspect {
        guard try FileManager.default.contentsOfDirectory(atPath: work.path).isEmpty else {
            throw PipelineError.unsafePath("Legacy reference inspection requires an empty staging directory")
        }
        let manifest = try PipelineManifestLoader.load(from: repo.appendingPathComponent(PipelinePath.manifest))
        try PipelineIO.verify(artifacts: manifest.modelInputs, repositoryRoot: repo)
        let findings = try PipelineIO.preflightReviewedInputs(manifest.sourceInputs, repositoryRoot: repo, crawlersRoot: crawlers)
        let preflight = ReviewedInputPreflightReport(findings: findings)
        try PipelineIO.writeJSON(preflight, to: work.appendingPathComponent("preflight.json"))
        let (snapshot, issues) = try CanonicalSnapshotBuilder.build(databaseURL: legacy)
        let validation = try DatabaseValidationReport(databaseRole: "candidate", snapshot: snapshot, issues: issues)
        try PipelineIO.writeJSON(validation, to: work.appendingPathComponent("validation.json"))
        if preflight.passed && validation.passed {
            try snapshot.exportReferenceRows(to: work)
            try PipelineIO.normalize(inputs: manifest.sourceInputs, repositoryRoot: repo,
                                     crawlersRoot: crawlers, destinationRoot: inputs)
        }
    } else {
        let output: URL
        let expectedGenerationID: String?
        if verifyExistingNative {
            output = URL(fileURLWithPath: arguments[6])
            expectedGenerationID = nil
        } else {
            output = work.appendingPathComponent("candidate/PokemonReference.sqlite")
            let metadata = try NSPersistentStoreCoordinator.metadataForPersistentStore(
                ofType: NSSQLiteStoreType,
                at: legacy,
                options: [NSReadOnlyPersistentStoreOption: true]
            )
            guard let generationID = metadata[NSStoreUUIDKey] as? String, !generationID.isEmpty else {
                throw PipelineError.generation("Could not read the legacy catalog generation ID")
            }
            guard generationID == arguments[6] else {
                throw PipelineError.generation("Legacy catalog generation ID changed before native generation")
            }
            try NativeCatalogGenerator.generate(
                repositoryRoot: repo,
                inputRoot: inputs,
                outputURL: output,
                inputIdentity: arguments[5],
                generationID: generationID
            )
            expectedGenerationID = generationID
        }
        let reader = try NativeCatalogReader.open(
            at: output,
            expectedInputIdentity: arguments[5],
            expectedGenerationID: expectedGenerationID
        )
        do {
            let decimals = try NativeCatalogReader.decimalStrings(reader: reader)
            try PipelineIO.writeJSON(decimals, to: work.appendingPathComponent("decimal-strings.json"))
            do {
                let typed = try NativeCatalogQualification.qualify(reader: reader, legacyURL: legacy)
                try PipelineIO.writeJSON(typed, to: work.appendingPathComponent("typed-reads.json"))
                let coexistenceTyped = try NativeCatalogQualification.qualifyCoexistence(
                    reader: reader,
                    legacyURL: legacy
                )
                try PipelineIO.writeJSON(coexistenceTyped, to: work.appendingPathComponent("coexistence-typed-reads.json"))
                let moves = try MoveReferenceQueries(reader: reader).readback()
                try PipelineIO.writeJSON(moves, to: work.appendingPathComponent("move-typed-reads.json"))
            } catch {
                // Keep both the read error and the candidate for independent projection.
                try PipelineIO.writeJSON(["error": String(describing: error)], to: work.appendingPathComponent("typed-error.json"))
            }
            try reader.close()
        } catch {
            try? reader.close()
            throw error
        }
    }
}

do {
    let arguments = Array(CommandLine.arguments.dropFirst())
    if arguments.first == "inspect-legacy-reference" || arguments.first == "generate-native-reference"
        || arguments.first == "verify-native-reference" {
        try runReferenceStage(arguments)
    } else {
        let options = try DatabasePipelineOptions.parse(
            arguments, currentDirectory: URL(fileURLWithPath: FileManager.default.currentDirectoryPath, isDirectory: true)
        )
        try PipelineCoordinator().run(options)
    }
} catch let error as PipelineError {
    FileHandle.standardError.write(Data("error: \(error.description)\n".utf8))
    exit(error.exitCode)
} catch {
    FileHandle.standardError.write(Data("error: \(error.localizedDescription)\n".utf8))
    exit(3)
}
