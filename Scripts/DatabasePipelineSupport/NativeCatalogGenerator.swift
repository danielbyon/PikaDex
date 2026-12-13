import Foundation
import PokedexCore
import SQLiteData

public enum NativeCatalogGenerator {
    /// Writes a closed reference catalog into an empty output directory.
    /// `generationID` must match the paired legacy store's NSStoreUUID.
    public static func generate(
        repositoryRoot: URL, inputRoot: URL, outputURL: URL, inputIdentity: String, generationID: String
    ) throws {
        let directory: URL = outputURL.deletingLastPathComponent()
        try PipelinePath.validateDerivedOutputRoot(directory, repositoryRoot: repositoryRoot)
        guard !inputIdentity.isEmpty else { throw PipelineError.usage("Missing reviewed input identity") }
        guard !generationID.isEmpty else { throw PipelineError.usage("Missing paired legacy store generation ID") }
        let files: FileManager = .default
        try files.createDirectory(at: directory, withIntermediateDirectories: true)
        guard try files.contentsOfDirectory(atPath: directory.path).isEmpty else {
            throw PipelineError.unsafePath("Native catalog generation requires an empty directory: \(directory.path)")
        }
        let staging: URL = directory.appendingPathComponent(".native-\(UUID().uuidString)", isDirectory: true)
        try files.createDirectory(at: staging, withIntermediateDirectories: false)
        defer { try? files.removeItem(at: staging) }
        let temporary: URL = staging.appendingPathComponent("PokemonReference.sqlite")
        try writeCatalog(
            repositoryRoot: repositoryRoot,
            inputRoot: inputRoot,
            outputURL: temporary,
            inputIdentity: inputIdentity,
            generationID: generationID
        )
        try requireClosedDatabase(temporary, in: staging, fileManager: files)
        // A same-volume hard link publishes the complete file and fails if another writer won.
        try files.linkItem(at: temporary, to: outputURL)
    }

    private static func writeCatalog(
        repositoryRoot: URL,
        inputRoot: URL,
        outputURL: URL,
        inputIdentity: String,
        generationID: String
    ) throws {
        let options: DatabaseLoaderOptions = try DatabaseLoaderOptions(
            repositoryRoot: repositoryRoot,
            inputRoot: inputRoot,
            outputDatabase: outputURL
        )
        let loader: Helper = Helper(options: options)
        let inputs: CatalogReferenceInputs = try CatalogReferenceInputs(loader: loader)
        let moves: CatalogMoveInputs = try CatalogMoveInputs(loader: loader)
        let coexistence: CatalogCoexistenceInputs = try CatalogCoexistenceInputs(loader: loader, reference: inputs)
        let evolutions: CatalogEvolutionInputs = try CatalogEvolutionInputs(
            loader: loader,
            reference: inputs,
            moves: moves.moves
        )
        let metadata: NativeCatalogMetadata = NativeCatalogMetadata(
            format: NativeCatalogSchema.format,
            version: NativeCatalogSchema.version,
            scope: NativeCatalogSchema.scope,
            inputIdentity: inputIdentity,
            generationID: generationID
        )
        let writer: DatabaseQueue = try DatabaseQueue(path: outputURL.path)
        do {
            try NativeCatalogSchema.migrator().migrate(writer)
            try writeCatalogRows(
                to: writer,
                loader: loader,
                inputs: inputs,
                moves: moves,
                coexistence: coexistence,
                evolutions: evolutions,
                metadata: metadata
            )
            try writer.close()
        } catch {
            try? writer.close()
            throw error
        }
    }

    private static func writeCatalogRows(
        to writer: DatabaseQueue,
        loader: Helper,
        inputs: CatalogReferenceInputs,
        moves: CatalogMoveInputs,
        coexistence: CatalogCoexistenceInputs,
        evolutions: CatalogEvolutionInputs,
        metadata: NativeCatalogMetadata
    ) throws {
        try writer.write { (db: Database) -> Void in
            try insertAllRows(
                in: db,
                loader: loader,
                inputs: inputs,
                moves: moves,
                coexistence: coexistence,
                evolutions: evolutions,
                metadata: metadata
            )
        }
    }

    private static func insertAllRows(
        in db: Database,
        loader: Helper,
        inputs: CatalogReferenceInputs,
        moves: CatalogMoveInputs,
        coexistence: CatalogCoexistenceInputs,
        evolutions: CatalogEvolutionInputs,
        metadata: NativeCatalogMetadata
    ) throws {
        try populate(db, inputs: inputs)
        try insertMoves(moves, into: db)
        try insertLearnsets(loader: loader, inputs: inputs, moves: moves, into: db)
        try insertCoexistence(coexistence, into: db)
        try insertEvolutions(evolutions, into: db)
        try insertMetadata(metadata, into: db)
    }

    private static func requireClosedDatabase(_ database: URL, in staging: URL, fileManager: FileManager) throws {
        guard try fileManager.contentsOfDirectory(atPath: staging.path) == [database.lastPathComponent] else {
            throw PipelineError.generation("Native writer left SQLite sidecars after closing")
        }
    }

    private static func insertMoves(_ inputs: CatalogMoveInputs, into db: Database) throws {
        // Limit the number of bound columns per INSERT on supported SQLite versions.
        for start in stride(from: 0, to: inputs.moves.count, by: 128) {
            let batch: [NativeMove] = Array(inputs.moves[start..<min(start + 128, inputs.moves.count)])
            try NativeMove.insert { batch }.execute(db)
        }
        for start in stride(from: 0, to: inputs.machines.count, by: 128) {
            let batch: [NativeMachine] = Array(inputs.machines[start..<min(start + 128, inputs.machines.count)])
            try NativeMachine.insert { batch }.execute(db)
        }
    }

    private static func insertLearnsets(
        loader: Helper,
        inputs: CatalogReferenceInputs,
        moves: CatalogMoveInputs,
        into db: Database
    ) throws {
        try CatalogLearnsets.insert(into: db, loader: loader, reference: inputs, moves: moves)
    }

    private static func insertCoexistence(_ inputs: CatalogCoexistenceInputs, into db: Database) throws {
        try inputs.insert(into: db)
    }

    private static func insertEvolutions(_ inputs: CatalogEvolutionInputs, into db: Database) throws {
        try inputs.insert(into: db)
    }

    private static func insertMetadata(_ metadata: NativeCatalogMetadata, into db: Database) throws {
        try NativeCatalogMetadata.insert { metadata }.execute(db)
    }

    private static func populate(_ db: Database, inputs: CatalogReferenceInputs) throws {
        try insertDatasets(into: db)
        try insertAbilities(inputs.abilities, into: db)
        try insertPokemon(inputs.pokemon, numbersBySpecies: inputs.numbersBySpecies, into: db)
    }

    private static func insertDatasets(into db: Database) throws {
        let datasets: [NativeDataset] = Game.allCases.map {
            NativeDataset(game: $0.rawValue, databaseIndex: $0.databaseIndex)
        }
        try NativeDataset.insert { datasets }.execute(db)
    }

    private static func insertAbilities(_ inputs: [CatalogReferenceInputs.AbilityInput], into db: Database) throws {
        for input in inputs {
            try insertAbility(input, into: db)
        }
    }

    private static func insertAbility(_ input: CatalogReferenceInputs.AbilityInput, into db: Database) throws {
        try NativeAbility.insert { input.ability }.execute(db)
        let descriptions: [NativeAbilityDescription] = input.descriptions.sorted { $0.key < $1.key }.map {
            NativeAbilityDescription(abilityName: input.ability.name, dataset: $0.key.rawValue, description: $0.value)
        }
        if !descriptions.isEmpty { try NativeAbilityDescription.insert { descriptions }.execute(db) }
    }

    private static func insertPokemon(
        _ inputs: [CatalogReferenceInputs.PokemonInput],
        numbersBySpecies: [Int: [String: Int]],
        into db: Database
    ) throws {
        for input in inputs where !input.forms.isEmpty {
            let pokemon: NativePokemon = input.pokemon
            try NativePokemon.insert { pokemon }.execute(db)
            let speciesNumbers: [String: Int] = numbersBySpecies[pokemon.speciesIndex] ?? [:]
            let orderedNumbers: [(key: String, value: Int)] = speciesNumbers.sorted { left, right in
                left.key < right.key
            }
            var numbers: [NativePokedexNumber] = []
            numbers.reserveCapacity(orderedNumbers.count)
            for entry in orderedNumbers {
                numbers.append(NativePokedexNumber(
                    pokemonID: pokemon.id,
                    dexKind: entry.key,
                    number: entry.value
                ))
            }
            if !numbers.isEmpty { try NativePokedexNumber.insert { numbers }.execute(db) }
            for form in input.forms {
                try insertForm(form, into: db)
            }
        }
    }

    private static func insertForm(_ input: CatalogReferenceInputs.FormInput, into db: Database) throws {
        try NativePokemonForm.insert { input.form }.execute(db)
        try NativeFormStats.insert {
            input.baseStats
            input.evYield
        }.execute(db)
        if !input.slots.isEmpty { try NativeFormAbility.insert { input.slots }.execute(db) }
    }
}
