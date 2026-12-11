import Foundation
import SQLiteData

public enum NativeCatalogReader {
    /// Opens an existing reference catalog and checks its version before returning the reader.
    public static func open(at url: URL) throws -> any DatabaseReader {
        var configuration = Configuration()
        configuration.readonly = true
        let queue = try DatabaseQueue(path: url.path, configuration: configuration)
        do {
            try queue.read { db in
                let metadata = try NativeCatalogMetadata.fetchAll(db)
                guard metadata.count == 1, let row = metadata.first,
                      row.format == NativeCatalogSchema.format, row.version == 1,
                      row.scope == NativeCatalogSchema.scope, !row.inputIdentity.isEmpty,
                      try NativeCatalogSchema.migrator().appliedIdentifiers(db) == [NativeCatalogSchema.migration] else {
                    throw PipelineError.validation("Unrecognized native reference catalog: \(url.path)")
                }
            }
        } catch {
            try? queue.close()
            throw error
        }
        return queue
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
