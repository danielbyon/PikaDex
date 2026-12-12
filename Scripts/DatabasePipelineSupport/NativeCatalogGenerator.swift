import Foundation
import PokedexCore
import SQLiteData

public enum NativeCatalogGenerator {
    /// Writes a closed reference catalog into an empty output directory.
    /// The input tree contains the normalized Research and Crawlers/Data directories.
    public static func generate(repositoryRoot: URL, inputRoot: URL, outputURL: URL, inputIdentity: String) throws {
        let directory = outputURL.deletingLastPathComponent()
        try PipelinePath.validateDerivedOutputRoot(directory, repositoryRoot: repositoryRoot)
        guard !inputIdentity.isEmpty else { throw PipelineError.usage("Missing reviewed input identity") }
        let files = FileManager.default
        try files.createDirectory(at: directory, withIntermediateDirectories: true)
        guard try files.contentsOfDirectory(atPath: directory.path).isEmpty else {
            throw PipelineError.unsafePath("Native catalog generation requires an empty directory: \(directory.path)")
        }
        let staging = directory.appendingPathComponent(".native-\(UUID().uuidString)", isDirectory: true)
        try files.createDirectory(at: staging, withIntermediateDirectories: false)
        defer { try? files.removeItem(at: staging) }
        let temporary = staging.appendingPathComponent("PokemonReference.sqlite")
        let options = try DatabaseLoaderOptions(repositoryRoot: repositoryRoot, inputRoot: inputRoot, outputDatabase: temporary)
        let loader = Helper(options: options)
        let inputs = try CatalogReferenceInputs(loader: loader)
        let moves = try CatalogMoveInputs(loader: loader)
        let writer = try DatabaseQueue(path: temporary.path)
        do {
            try NativeCatalogSchema.migrator().migrate(writer)
            try writer.write { db in
                try populate(db, inputs: inputs)
                try insertMoves(moves, into: db)
                try CatalogLearnsets.insert(into: db, loader: loader, reference: inputs, moves: moves)
                let evolutions = try CatalogEvolutionInputs(loader: loader, reference: inputs, moves: moves.moves)
                try evolutions.insert(into: db)
                let metadata = NativeCatalogMetadata(format: NativeCatalogSchema.format, version: NativeCatalogSchema.version,
                                                     scope: NativeCatalogSchema.scope, inputIdentity: inputIdentity)
                try NativeCatalogMetadata.insert { metadata }.execute(db)
            }
            try writer.close()
        } catch {
            try? writer.close()
            throw error
        }
        guard try files.contentsOfDirectory(atPath: staging.path) == [temporary.lastPathComponent] else {
            throw PipelineError.generation("Native writer left SQLite sidecars after closing")
        }
        // A same-volume hard link publishes the complete file and fails if another writer won.
        try files.linkItem(at: temporary, to: outputURL)
    }

    private static func insertMoves(_ inputs: CatalogMoveInputs, into db: Database) throws {
        // Limit the number of bound columns per INSERT on supported SQLite versions.
        for start in stride(from: 0, to: inputs.moves.count, by: 128) {
            let batch = Array(inputs.moves[start..<min(start + 128, inputs.moves.count)])
            try NativeMove.insert { batch }.execute(db)
        }
        for start in stride(from: 0, to: inputs.machines.count, by: 128) {
            let batch = Array(inputs.machines[start..<min(start + 128, inputs.machines.count)])
            try NativeMachine.insert { batch }.execute(db)
        }
    }

    private static func populate(_ db: Database, inputs: CatalogReferenceInputs) throws {
        let datasets = Game.allCases.map { NativeDataset(game: $0.rawValue, databaseIndex: $0.databaseIndex) }
        try NativeDataset.insert { datasets }.execute(db)
        for input in inputs.abilities {
            try NativeAbility.insert { input.ability }.execute(db)
            let descriptions = input.descriptions.sorted { $0.key < $1.key }.map { game, description in
                NativeAbilityDescription(abilityName: input.ability.name, dataset: game.rawValue, description: description)
            }
            if !descriptions.isEmpty { try NativeAbilityDescription.insert { descriptions }.execute(db) }
        }
        for input in inputs.pokemon where !input.forms.isEmpty {
            let pokemon = input.pokemon
            try NativePokemon.insert { pokemon }.execute(db)
            let numbers = (inputs.numbersBySpecies[pokemon.speciesIndex] ?? [:]).sorted { $0.key < $1.key }.map { kind, number in
                NativePokedexNumber(pokemonID: pokemon.id, dexKind: kind, number: number)
            }
            if !numbers.isEmpty { try NativePokedexNumber.insert { numbers }.execute(db) }
            for entry in input.forms {
                try NativePokemonForm.insert { entry.form }.execute(db)
                try NativeFormStats.insert {
                    entry.baseStats
                    entry.evYield
                }.execute(db)
                if !entry.slots.isEmpty { try NativeFormAbility.insert { entry.slots }.execute(db) }
            }
        }
    }
}
