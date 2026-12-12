import Foundation
import SQLiteData

public enum NativeCatalogReader {
    /// Opens a closed catalog read-only and checks it against the caller's reviewed input identity.
    public static func open(at url: URL, expectedInputIdentity: String) throws -> any DatabaseReader {
        var configuration = Configuration()
        configuration.readonly = true
        do {
            let queue = try DatabaseQueue(path: url.path, configuration: configuration)
            try queue.read { db in
                let migrator = NativeCatalogSchema.migrator()
                let migrations = try String.fetchAll(db, sql: "SELECT identifier FROM grdb_migrations ORDER BY rowid")
                guard migrations == migrator.migrations else {
                    throw PipelineError.validation("Unexpected native catalog migrations at \(url.path): \(migrations)")
                }
                let metadata = try NativeCatalogMetadata.fetchAll(db)
                guard metadata.count == 1, let row = metadata.first,
                      row.format == NativeCatalogSchema.format, row.version == NativeCatalogSchema.version,
                      row.scope == NativeCatalogSchema.scope else {
                    throw PipelineError.validation("Unexpected native catalog metadata at \(url.path)")
                }
                guard !expectedInputIdentity.isEmpty, row.inputIdentity == expectedInputIdentity else {
                    throw PipelineError.validation("Native catalog input identity mismatch at \(url.path)")
                }
                guard try !migrator.hasSchemaChanges(db) else {
                    throw PipelineError.validation("Native catalog schema differs from its migrations at \(url.path)")
                }
            }
            return queue
        } catch let error as PipelineError {
            throw error
        } catch {
            throw PipelineError.validation("Cannot open native catalog at \(url.path): \(error)")
        }
    }

    /// Renders each distinct stored Double as the schema-v2 Core Data snapshot
    /// does. The bit-pattern key lets the projection look up the exact REAL it read.
    public static func decimalStrings(reader: any DatabaseReader) throws -> [String: String] {
        try reader.read { db in
            let dimensions = try NativePokemonForm.select { ($0.heightInMeters, $0.weightInKilograms) }.fetchAll(db)
            let ratios = try NativePokemon.select(\.maleRatio).fetchAll(db)
            var bits = Set(ratios.compactMap { $0?.bitPattern })
            for (height, weight) in dimensions {
                bits.insert(height.bitPattern)
                bits.insert(weight.bitPattern)
            }
            var strings: [String: String] = [:]
            for pattern in bits {
                strings[String(pattern, radix: 16)] = NSNumber(value: Double(bitPattern: pattern)).stringValue
            }
            return strings
        }
    }
}
