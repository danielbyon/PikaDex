import DatabasePipelineSupport
import Foundation

/// Export only the relationships used by the scoped projection. The full snapshot
/// is still validated and hashed in this process before these streams are written.
private func exportReferenceRows(_ snapshot: CanonicalDatabaseSnapshot, to directory: URL) throws {
    let relationships: [String: Set<String>] = [
        "StoredAbility": [],
        "StoredPokemon": ["z_forms", "z_pokedexNumbers"],
        "StoredPokemonForm": ["z_pokemon", "z_baseStats", "z_evYield", "z_primaryAbility", "z_secondaryAbility", "z_hiddenAbility",
                              "z_learnsetEntries", "z_evolutions"],
        "StoredStats": [],
        "StoredPokedexNumbers": ["z_pokemon"],
        "StoredMove": [],
        "StoredMachine": ["z_move"],
        "StoredLearnsetEntry": ["z_form", "z_move", "z_machine", "z_fathers"],
        "StoredEvolution": ["z_from", "z_to", "move", "pokemon", "ability", "item"]
    ]
    let encoder = JSONEncoder()
    encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
    for entity in snapshot.entities {
        guard let edges = relationships[entity.name] else { continue }
        let file = directory.appendingPathComponent(entity.name + ".jsonl")
        try Data().write(to: file, options: .withoutOverwriting)
        let handle = try FileHandle(forWritingTo: file)
        do {
            var buffer = Data()
            for row in entity.records {
                let scoped = CanonicalDatabaseSnapshot.Record(
                    key: row.key, attributes: row.attributes,
                    relationships: row.relationships.filter { edges.contains($0.name) }
                )
                buffer.append(try encoder.encode(scoped))
                buffer.append(0x0A)
                if buffer.count >= 512 * 1024 {
                    try handle.write(contentsOf: buffer)
                    buffer.removeAll(keepingCapacity: true)
                }
            }
            try handle.write(contentsOf: buffer)
            try handle.close()
        } catch {
            try? handle.close()
            throw error
        }
    }
}

/// Private stages of verify-pokemon-reference run in separate processes so that
/// native generation does not retain the full legacy snapshot in memory.
private func runReferenceStage(_ arguments: [String]) throws {
    let inspect = arguments[0] == "inspect-legacy-reference"
    guard arguments.count == (inspect ? 5 : 6) else {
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
            try exportReferenceRows(snapshot, to: work)
            try PipelineIO.normalize(inputs: manifest.sourceInputs, repositoryRoot: repo,
                                     crawlersRoot: crawlers, destinationRoot: inputs)
        }
    } else {
        let output = work.appendingPathComponent("candidate/PokemonReference.sqlite")
        try NativeCatalogGenerator.generate(repositoryRoot: repo, inputRoot: inputs, outputURL: output, inputIdentity: arguments[5])
        let reader = try NativeCatalogReader.open(at: output, expectedInputIdentity: arguments[5])
        do {
            let decimals = try NativeCatalogReader.decimalStrings(reader: reader)
            try PipelineIO.writeJSON(decimals, to: work.appendingPathComponent("decimal-strings.json"))
            do {
                let typed = try PokemonReferenceQueries.qualify(reader: reader, legacyURL: legacy)
                try PipelineIO.writeJSON(typed, to: work.appendingPathComponent("typed-reads.json"))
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
    if arguments.first == "inspect-legacy-reference" || arguments.first == "generate-native-reference" {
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
