import CoreData
import CryptoKit
import Darwin
import Foundation
import SQLiteData

/// Binds the exact legacy and native files that belong to one catalog generation.
public struct CatalogPairManifest: Codable, Equatable, Sendable {
    public struct Artifacts: Codable, Equatable, Sendable {
        public let legacy: LegacyArtifact
        public let native: NativeArtifact
    }

    public struct LegacyArtifact: Codable, Equatable, Sendable {
        public let fileName: String
        public let format: String
        public let sha256: String
        public let bytes: Int64
        public let generationID: String
    }

    public struct NativeArtifact: Codable, Equatable, Sendable {
        public let fileName: String
        public let format: String
        public let schemaVersion: Int
        public let scope: String
        public let sha256: String
        public let bytes: Int64
        public let generationID: String
    }

    public let format: String
    public let schemaVersion: Int
    public let generationID: String
    public let inputIdentity: String
    public let artifacts: Artifacts
}

public enum NativeCatalogReader {
    private static let pairFileName = "CatalogPair.json"
    private static let legacyFileName = "Pokedex.sqlite"
    private static let nativeFileName = "PokemonReference.sqlite"

    /// Opens a closed catalog read-only and checks its schema and reviewed identities.
    public static func open(
        at url: URL, expectedInputIdentity: String, expectedGenerationID: String? = nil
    ) throws -> any DatabaseReader {
        var configuration = Configuration()
        configuration.readonly = true
        do {
            let queue = try DatabaseQueue(path: url.path, configuration: configuration)
            try queue.read { db in
                let migrator = NativeCatalogSchema.migrator()
                let migrations = try String.fetchAll(db, sql: "SELECT identifier FROM grdb_migrations ORDER BY rowid")
                guard migrations == migrator.migrations else {
                    throw NativeCatalogError.validation("Unexpected native catalog migration history")
                }
                guard try Int.fetchOne(db, sql: "SELECT COUNT(*) FROM catalogMetadata") == 1,
                      let format = try String.fetchOne(db, sql: "SELECT format FROM catalogMetadata"),
                      let version = try Int.fetchOne(db, sql: "SELECT version FROM catalogMetadata"),
                      let scope = try String.fetchOne(db, sql: "SELECT scope FROM catalogMetadata"),
                      let inputIdentity = try String.fetchOne(db, sql: "SELECT inputIdentity FROM catalogMetadata"),
                      let generationID = try String.fetchOne(db, sql: "SELECT generationID FROM catalogMetadata") else {
                    throw NativeCatalogError.validation("Unexpected native catalog metadata")
                }
                guard format == NativeCatalogSchema.format, version == NativeCatalogSchema.version,
                      scope == NativeCatalogSchema.scope, !generationID.isEmpty else {
                    throw NativeCatalogError.validation("Unexpected native catalog metadata")
                }
                guard !expectedInputIdentity.isEmpty, inputIdentity == expectedInputIdentity else {
                    throw NativeCatalogError.inputIdentityMismatch(
                        expected: expectedInputIdentity,
                        observed: inputIdentity
                    )
                }
                if let expectedGenerationID,
                   expectedGenerationID.isEmpty || generationID != expectedGenerationID {
                    throw NativeCatalogError.generationIdentityMismatch(
                        expected: expectedGenerationID,
                        observed: generationID
                    )
                }
                guard try !migrator.hasSchemaChanges(db) else {
                    throw NativeCatalogError.validation("Native catalog schema differs from its migrations")
                }
                guard try Bool.fetchOne(db, sql: "SELECT NOT EXISTS (SELECT 1 FROM pragma_foreign_key_check)") == true else {
                    throw NativeCatalogError.validation("Native catalog contains a foreign-key violation")
                }
            }
            return queue
        } catch let error as NativeCatalogError {
            throw error
        } catch {
            throw NativeCatalogError.openFailed(underlying: error)
        }
    }

    /// Verifies both named artifacts and their shared identities before opening the native catalog.
    public static func openPair(at directory: URL) throws -> any DatabaseReader {
        do {
            var directoryInfo = stat()
            guard lstat(directory.path, &directoryInfo) == 0 else {
                throw posixFailure(errno)
            }
            guard (directoryInfo.st_mode & S_IFMT) == S_IFDIR else {
                throw NativeCatalogError.validation("Catalog pair path is not a regular directory")
            }
            let expectedNames = Set([pairFileName, legacyFileName, nativeFileName])
            let names = try FileManager.default.contentsOfDirectory(atPath: directory.path)
            guard names.count == expectedNames.count, Set(names) == expectedNames else {
                throw NativeCatalogError.validation("Catalog pair directory must contain exactly its manifest and two artifacts")
            }

            return try openPair(
                legacyURL: directory.appendingPathComponent(legacyFileName, isDirectory: false),
                nativeURL: directory.appendingPathComponent(nativeFileName, isDirectory: false),
                descriptorURL: directory.appendingPathComponent(pairFileName, isDirectory: false)
            )
        } catch let error as NativeCatalogError {
            throw error
        } catch {
            throw NativeCatalogError.openFailed(underlying: error)
        }
    }

    /// Verifies a pair when its files share a directory that may contain other bundle resources.
    ///
    /// The descriptor and both artifacts must use the canonical filenames recorded by the
    /// pair contract. Each path must resolve directly to a safe regular file whose bytes,
    /// size, schema, and generation identity match the descriptor.
    public static func openPair(
        legacyURL: URL, nativeURL: URL, descriptorURL: URL
    ) throws -> any DatabaseReader {
        do {
            guard legacyURL.isFileURL, nativeURL.isFileURL, descriptorURL.isFileURL,
                  legacyURL.lastPathComponent == legacyFileName,
                  nativeURL.lastPathComponent == nativeFileName,
                  descriptorURL.lastPathComponent == pairFileName else {
                throw NativeCatalogError.validation("Catalog pair URLs must use the canonical artifact filenames")
            }
            let parentPaths = [legacyURL, nativeURL, descriptorURL].map {
                $0.standardizedFileURL.deletingLastPathComponent().path
            }
            guard Set(parentPaths).count == 1 else {
                throw NativeCatalogError.validation("Catalog pair files must share one parent directory")
            }
            try requireNoSQLiteSidecars(for: legacyURL)
            try requireNoSQLiteSidecars(for: nativeURL)

            let pairData = try readRegularFile(descriptorURL, maximumBytes: 1_048_576)
            guard let object = try JSONSerialization.jsonObject(with: pairData) as? [String: Any] else {
                throw NativeCatalogError.validation("Catalog pair manifest must be a JSON object")
            }
            try requireKeys(object, ["format", "schemaVersion", "generationID", "inputIdentity", "artifacts"], "pair")
            guard let artifacts = object["artifacts"] as? [String: Any] else {
                throw NativeCatalogError.validation("Catalog pair artifact map is invalid")
            }
            try requireKeys(artifacts, ["legacy", "native"], "artifacts")
            guard let legacy = artifacts["legacy"] as? [String: Any],
                  let native = artifacts["native"] as? [String: Any] else {
                throw NativeCatalogError.validation("Catalog pair artifacts are invalid")
            }
            try requireKeys(legacy, ["fileName", "format", "sha256", "bytes", "generationID"], "legacy artifact")
            try requireKeys(native, ["fileName", "format", "schemaVersion", "scope", "sha256", "bytes", "generationID"], "native artifact")

            let manifest = try JSONDecoder().decode(CatalogPairManifest.self, from: pairData)
            guard manifest.format == "PokedexCatalogPair", manifest.schemaVersion == 1,
                  !manifest.generationID.isEmpty, !manifest.inputIdentity.isEmpty,
                  manifest.artifacts.legacy.fileName == legacyFileName,
                  manifest.artifacts.legacy.format == "CoreData",
                  manifest.artifacts.native.fileName == nativeFileName,
                  manifest.artifacts.native.format == NativeCatalogSchema.format,
                  manifest.artifacts.native.schemaVersion == NativeCatalogSchema.version,
                  manifest.artifacts.native.scope == NativeCatalogSchema.scope,
                  manifest.artifacts.legacy.generationID == manifest.generationID,
                  manifest.artifacts.native.generationID == manifest.generationID else {
                throw NativeCatalogError.validation("Catalog pair descriptor identity or format is invalid")
            }

            let legacyIdentity = try fileIdentity(legacyURL)
            let nativeIdentity = try fileIdentity(nativeURL)
            guard legacyIdentity.sha256 == manifest.artifacts.legacy.sha256,
                  legacyIdentity.bytes == manifest.artifacts.legacy.bytes,
                  nativeIdentity.sha256 == manifest.artifacts.native.sha256,
                  nativeIdentity.bytes == manifest.artifacts.native.bytes else {
                throw NativeCatalogError.validation("Catalog pair artifact hash or size mismatch")
            }

            let legacyMetadata = try NSPersistentStoreCoordinator.metadataForPersistentStore(
                ofType: NSSQLiteStoreType, at: legacyURL, options: [NSReadOnlyPersistentStoreOption: true]
            )
            guard let storeUUID = legacyMetadata[NSStoreUUIDKey] as? String,
                  !storeUUID.isEmpty, storeUUID == manifest.generationID else {
                throw NativeCatalogError.validation("Legacy Core Data store UUID differs from the catalog pair generation ID")
            }

            guard sameFile(legacyIdentity.information, try fileState(legacyURL)) else {
                throw NativeCatalogError.validation("Legacy artifact changed during pair validation")
            }
            let reader = try open(
                at: nativeURL, expectedInputIdentity: manifest.inputIdentity,
                expectedGenerationID: manifest.generationID
            )
            guard sameFile(nativeIdentity.information, try fileState(nativeURL)) else {
                throw NativeCatalogError.validation("Native artifact changed while the pair was opened")
            }
            try requireNoSQLiteSidecars(for: legacyURL)
            try requireNoSQLiteSidecars(for: nativeURL)
            return reader
        } catch let error as NativeCatalogError {
            throw error
        } catch {
            throw NativeCatalogError.openFailed(underlying: error)
        }
    }

    /// Renders each stored Double as the canonical snapshot did when it read Core Data.
    public static func decimalStrings(reader: any DatabaseReader) throws -> [String: String] {
        try reader.read { db in
            let dimensions = try NativePokemonForm.select { ($0.heightInMeters, $0.weightInKilograms) }.fetchAll(db)
            let ratios = try NativePokemon.select(\.maleRatio).fetchAll(db)
            let berrySizes = try NativeBerryItemInfo.select(\.sizeInCm).fetchAll(db)
            var bits = Set(ratios.compactMap { $0?.bitPattern })
            for (height, weight) in dimensions {
                bits.insert(height.bitPattern)
                bits.insert(weight.bitPattern)
            }
            for size in berrySizes {
                bits.insert(size.bitPattern)
            }
            var strings: [String: String] = [:]
            for pattern in bits {
                strings[String(pattern, radix: 16)] = NSNumber(value: Double(bitPattern: pattern)).stringValue
            }
            return strings
        }
    }

    private static func requireKeys(_ value: [String: Any], _ expected: Set<String>, _ label: String) throws {
        guard Set(value.keys) == expected else {
            throw NativeCatalogError.validation("Catalog pair \(label) has unexpected fields")
        }
    }

    private static func readRegularFile(_ url: URL, maximumBytes: Int) throws -> Data {
        let descriptor = try openRegularFile(url)
        defer { _ = Darwin.close(descriptor) }
        var info = stat()
        guard fstat(descriptor, &info) == 0 else {
            throw posixFailure(errno)
        }
        guard info.st_size >= 0, info.st_size <= Int64(maximumBytes) else {
            throw NativeCatalogError.validation("Catalog pair manifest is too large or unreadable")
        }
        var data = Data()
        data.reserveCapacity(Int(info.st_size))
        var buffer = [UInt8](repeating: 0, count: 16 * 1024)
        while true {
            let count = buffer.withUnsafeMutableBytes { bytes in
                Darwin.read(descriptor, bytes.baseAddress!, bytes.count)
            }
            if count < 0 {
                let errorNumber = errno
                if errorNumber == EINTR { continue }
                throw posixFailure(errorNumber)
            }
            if count == 0 { break }
            data.append(contentsOf: buffer.prefix(count))
            guard data.count <= maximumBytes else {
                throw NativeCatalogError.validation("Catalog pair manifest is too large")
            }
        }
        var after = stat()
        guard fstat(descriptor, &after) == 0 else {
            throw posixFailure(errno)
        }
        guard sameFile(info, after), Int64(data.count) == info.st_size else {
            throw NativeCatalogError.validation("Catalog pair manifest changed while it was read")
        }
        return data
    }

    private static func requireNoSQLiteSidecars(for url: URL) throws {
        for suffix in ["-wal", "-shm", "-journal"] {
            var information = stat()
            if lstat(url.path + suffix, &information) == 0 {
                throw NativeCatalogError.validation("SQLite sidecar exists beside catalog pair artifact: \(url.lastPathComponent)\(suffix)")
            }
            let errorNumber = errno
            guard errorNumber == ENOENT else {
                throw posixFailure(errorNumber)
            }
        }
    }

    private struct FileIdentity {
        let sha256: String
        let bytes: Int64
        let information: stat
    }

    private static func fileIdentity(_ url: URL) throws -> FileIdentity {
        let descriptor = try openRegularFile(url)
        defer { _ = Darwin.close(descriptor) }
        var before = stat()
        guard fstat(descriptor, &before) == 0 else {
            throw posixFailure(errno)
        }
        guard before.st_size > 0 else {
            throw NativeCatalogError.validation("Catalog pair artifact is empty or unreadable: \(url.lastPathComponent)")
        }
        var hasher = SHA256()
        let buffer = UnsafeMutableRawPointer.allocate(byteCount: 256 * 1024, alignment: 16)
        defer { buffer.deallocate() }
        while true {
            let count = Darwin.read(descriptor, buffer, 256 * 1024)
            if count < 0 {
                let errorNumber = errno
                if errorNumber == EINTR { continue }
                throw posixFailure(errorNumber)
            }
            if count == 0 { break }
            hasher.update(data: Data(bytes: buffer, count: count))
        }
        var after = stat()
        guard fstat(descriptor, &after) == 0 else {
            throw posixFailure(errno)
        }
        guard sameFile(before, after) else {
            throw NativeCatalogError.validation("Catalog pair artifact changed while hashing: \(url.lastPathComponent)")
        }
        let digest = hasher.finalize().map { String(format: "%02x", $0) }.joined()
        return FileIdentity(sha256: digest, bytes: Int64(before.st_size), information: before)
    }

    private static func fileState(_ url: URL) throws -> stat {
        let descriptor = try openRegularFile(url)
        defer { _ = Darwin.close(descriptor) }
        var information = stat()
        guard fstat(descriptor, &information) == 0 else {
            throw posixFailure(errno)
        }
        return information
    }

    private static func openRegularFile(_ url: URL) throws -> Int32 {
        var info = stat()
        guard lstat(url.path, &info) == 0 else {
            throw posixFailure(errno)
        }
        guard (info.st_mode & S_IFMT) == S_IFREG else {
            throw NativeCatalogError.validation("Catalog pair artifact is not a safe regular file: \(url.lastPathComponent)")
        }
        let descriptor = Darwin.open(url.path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC)
        guard descriptor >= 0 else {
            throw posixFailure(errno)
        }
        var opened = stat()
        guard fstat(descriptor, &opened) == 0 else {
            let error = posixFailure(errno)
            _ = Darwin.close(descriptor)
            throw error
        }
        guard sameFile(info, opened) else {
            _ = Darwin.close(descriptor)
            throw NativeCatalogError.validation("Catalog pair artifact changed before it was opened")
        }
        return descriptor
    }

    private static func posixFailure(_ errorNumber: Int32) -> NativeCatalogError {
        .openFailed(underlying: NSError(domain: NSPOSIXErrorDomain, code: Int(errorNumber)))
    }

    private static func sameFile(_ lhs: stat, _ rhs: stat) -> Bool {
        lhs.st_dev == rhs.st_dev && lhs.st_ino == rhs.st_ino && lhs.st_mode == rhs.st_mode &&
            lhs.st_size == rhs.st_size && lhs.st_mtimespec.tv_sec == rhs.st_mtimespec.tv_sec &&
            lhs.st_mtimespec.tv_nsec == rhs.st_mtimespec.tv_nsec &&
            lhs.st_ctimespec.tv_sec == rhs.st_ctimespec.tv_sec &&
            lhs.st_ctimespec.tv_nsec == rhs.st_ctimespec.tv_nsec
    }
}
