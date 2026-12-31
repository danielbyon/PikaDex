import Foundation

/// The checked-in contract for reproducible database generation.
///
/// The manifest records every reviewed export that the loader may read.
/// Pipeline verification rejects files that are absent, changed, malformed, or
/// consumed without a manifest entry; it never repairs the reviewed input set
/// by downloading data or inferring a manual spreadsheet transformation.
public struct PipelineManifest: Codable, Equatable, Sendable {
  /// Manifest version the loader understands.
  public static let supportedSchemaVersion = 4

  /// Version of the schema used to interpret the data.
  public let schemaVersion: Int
  /// Version expected for canonical database comparisons.
  public let canonicalSnapshotSchemaVersion: Int
  /// Source data required for generation.
  public let sourceInputs: [SourceInput]
  /// Model files used to build the database.
  public let modelInputs: [Artifact]
  /// Steps for obtaining the source inputs.
  public let acquisitionSteps: [AcquisitionStep]
  /// Tool versions required by the pipeline.
  public let toolchain: Toolchain

  /// Describes the source files, model, acquisition steps and required tools.
  public init(
    schemaVersion: Int,
    canonicalSnapshotSchemaVersion: Int,
    sourceInputs: [SourceInput],
    modelInputs: [Artifact],
    acquisitionSteps: [AcquisitionStep],
    toolchain: Toolchain,
  ) {
    self.schemaVersion = schemaVersion
    self.canonicalSnapshotSchemaVersion = canonicalSnapshotSchemaVersion
    self.sourceInputs = sourceInputs
    self.modelInputs = modelInputs
    self.acquisitionSteps = acquisitionSteps
    self.toolchain = toolchain
  }

  /// Description and provenance of a source file.
  public struct SourceInput: Codable, Equatable, Sendable {
    /// Encoding structure used to read an input.
    public enum Format: String, Codable, Sendable {
      case json
      case tsv
      case text
    }

    /// Path to the file described by this manifest entry.
    public let path: String
    /// SHA-256 digest of the file contents.
    public let sha256: String
    /// Format identifier used to interpret this file.
    public let format: Format
    /// Origin of the source data.
    public let provenance: String
    /// Character encoding of the input.
    public let encoding: String
    /// Separator between fields.
    public let delimiter: String?
    /// Column names that must appear in the input.
    public let requiredHeaders: [String]
    /// Rule used to distinguish source records.
    public let rowIdentity: RowIdentityPolicy
    /// Significance of the input row order.
    public let orderingSemantics: String
    /// Sources used to produce this input.
    public let upstreamSources: [String]
    /// Document maintained by the data editor.
    public let manualDocument: String?
    /// Worksheet containing the manually curated rows.
    public let manualWorksheet: String?
    /// Manual operation that produces this input.
    public let responsibleManualStep: String
    /// Reason the input cannot be transformed automatically.
    public let transformationBlocker: String?

    /// Records the file's expected digest, layout and provenance.
    public init(
      path: String,
      sha256: String,
      format: Format,
      provenance: String,
      encoding: String = "utf-8",
      delimiter: String? = nil,
      requiredHeaders: [String] = [],
      rowIdentity: RowIdentityPolicy = .init(kind: .unorderedMultiset),
      orderingSemantics: String = "Canonical document-key order",
      upstreamSources: [String] = [],
      manualDocument: String? = nil,
      manualWorksheet: String? = nil,
      responsibleManualStep: String = "Review and approve the loader input",
      transformationBlocker: String? = nil,
    ) {
      self.path = path
      self.sha256 = sha256
      self.format = format
      self.provenance = provenance
      self.encoding = encoding
      self.delimiter = delimiter
      self.requiredHeaders = requiredHeaders
      self.rowIdentity = rowIdentity
      self.orderingSemantics = orderingSemantics
      self.upstreamSources = upstreamSources
      self.manualDocument = manualDocument
      self.manualWorksheet = manualWorksheet
      self.responsibleManualStep = responsibleManualStep
      self.transformationBlocker = transformationBlocker
    }

    /// Declares the identity contract the existing loader actually applies.
    public struct RowIdentityPolicy: Codable, Equatable, Sendable {
      /// Strategies for identifying input rows.
      public enum Kind: String, Codable, Sendable {
        case uniqueKey
        case compositeUniqueKey
        case orderedMultiset
        case unorderedMultiset
        case positionalTable
      }

      /// Rule used to identify a source row.
      public let kind: Kind
      /// Columns used to identify a row.
      public let columns: [String]

      /// Defines how to identify each source row and which columns to use.
      public init(kind: Kind, columns: [String] = []) {
        self.kind = kind
        self.columns = columns
      }
    }
  }

  /// Path and expected digest of a pipeline file.
  public struct Artifact: Codable, Equatable, Sendable {
    /// Path to the file described by this manifest entry.
    public let path: String
    /// SHA-256 digest of the file contents.
    public let sha256: String

    /// Pins the file at this path to the supplied digest.
    public init(path: String, sha256: String) {
      self.path = path
      self.sha256 = sha256
    }
  }

  /// Instructions for obtaining a set of inputs.
  public struct AcquisitionStep: Codable, Equatable, Sendable {
    /// Name used to reference this step.
    public let identifier: String
    /// Script that performs the acquisition.
    public let script: String
    /// Files produced by this step.
    public let outputs: [String]
    /// Hosts this acquisition step may contact.
    public let allowedHosts: [String]
    /// Whether this step has been verified.
    public let verified: Bool
    /// Reason the step cannot proceed.
    public let blocker: String?

    /// Declares the acquisition script, expected outputs and permitted hosts.
    public init(
      identifier: String,
      script: String,
      outputs: [String],
      allowedHosts: [String],
      verified: Bool,
      blocker: String?,
    ) {
      self.identifier = identifier
      self.script = script
      self.outputs = outputs
      self.allowedHosts = allowedHosts
      self.verified = verified
      self.blocker = blocker
    }
  }

  /// Expected tools and language settings for generation.
  public struct Toolchain: Codable, Equatable, Sendable {
    /// Required Xcode version.
    public let xcode: String
    /// Swift language mode for compiling the pipeline.
    public let swiftLanguageMode: String
    /// Required Python version.
    public let python: String
    /// Tools needed to acquire the input files.
    public let acquisitionRequirements: String

    /// Specifies the versions needed to acquire and build the catalog.
    public init(xcode: String, swiftLanguageMode: String, python: String, acquisitionRequirements: String) {
      self.xcode = xcode
      self.swiftLanguageMode = swiftLanguageMode
      self.python = python
      self.acquisitionRequirements = acquisitionRequirements
    }
  }
}

/// Loads the description of reviewed pipeline inputs.
public enum PipelineManifestLoader {
  /// Loads and validates a manifest without consulting the network.
  public static func load(from url: URL) throws -> PipelineManifest {
    let data: Data
    do { data = try Data(contentsOf: url) } catch {
      throw PipelineError.missingPrerequisite("Pipeline manifest is missing or unreadable: \(url.path)")
    }

    let manifest: PipelineManifest
    do { manifest = try JSONDecoder().decode(PipelineManifest.self, from: data) } catch {
      throw PipelineError.invalidManifest("Could not decode \(url.lastPathComponent): \(error.localizedDescription)")
    }

    guard manifest.schemaVersion == PipelineManifest.supportedSchemaVersion else {
      throw PipelineError.invalidManifest(
        "Unsupported manifest schema \(manifest.schemaVersion); expected \(PipelineManifest.supportedSchemaVersion)"
      )
    }
    guard manifest.canonicalSnapshotSchemaVersion == CanonicalDatabaseSnapshot.schemaVersion else {
      throw PipelineError.invalidManifest(
        "Manifest snapshot schema \(manifest.canonicalSnapshotSchemaVersion) does not match tooling schema \(CanonicalDatabaseSnapshot.schemaVersion)"
      )
    }

    let paths = manifest.sourceInputs.map(\.path)
    guard Set(paths).count == paths.count else {
      throw PipelineError.invalidManifest("Source input paths must be unique")
    }
    guard paths == paths.sorted() else { throw PipelineError.invalidManifest("Source input paths must be sorted") }
    guard manifest.sourceInputs.allSatisfy({ PipelinePath.isRepositoryRelative($0.path) }) else {
      throw PipelineError.invalidManifest("Source input paths must be normalized repository-relative paths")
    }
    let hex = CharacterSet(charactersIn: "0123456789abcdef")
    guard
      manifest.sourceInputs.allSatisfy({
        $0.sha256.count == 64 && $0.sha256.unicodeScalars.allSatisfy(hex.contains) && !$0.provenance.isEmpty
          && $0.encoding == "utf-8" && !$0.orderingSemantics.isEmpty && !$0.responsibleManualStep.isEmpty
          && $0.upstreamSources.allSatisfy(PipelinePath.isRepositoryRelative)
      })
    else {
      throw PipelineError.invalidManifest(
        "Reviewed inputs require lowercase SHA-256 values, UTF-8 encoding, explicit row identity, ordering, provenance, and a responsible manual step"
      )
    }
    guard
      manifest.sourceInputs.allSatisfy({ input in
        switch input.format {
        case .tsv:
          guard input.delimiter == "\t", !input.requiredHeaders.isEmpty else { return false }
          switch input.rowIdentity.kind {
          case .uniqueKey:
            return input.rowIdentity.columns.count == 1
              && input.rowIdentity.columns.allSatisfy(input.requiredHeaders.contains)
          case .compositeUniqueKey:
            return input.rowIdentity.columns.count > 1
              && input.rowIdentity.columns.allSatisfy(input.requiredHeaders.contains)
          case .orderedMultiset, .unorderedMultiset: return input.rowIdentity.columns.isEmpty
          case .positionalTable: return !input.rowIdentity.columns.isEmpty
          }
        case .json, .text:
          return input.delimiter == nil && input.requiredHeaders.isEmpty
            && [.orderedMultiset, .unorderedMultiset].contains(input.rowIdentity.kind)
        }
      })
    else {
      throw PipelineError.invalidManifest(
        "Reviewed inputs require a format-compatible unique, multiset, or positional row-identity policy"
      )
    }

    let acquisitionIdentifiers = manifest.acquisitionSteps.map(\.identifier)
    guard Set(acquisitionIdentifiers).count == acquisitionIdentifiers.count else {
      throw PipelineError.invalidManifest("Acquisition identifiers must be unique")
    }
    guard
      manifest.acquisitionSteps.allSatisfy({ step in
        !step.identifier.isEmpty && !step.allowedHosts.isEmpty
          && step.allowedHosts == Array(Set(step.allowedHosts)).sorted()
          && step.script == URL(fileURLWithPath: step.script).lastPathComponent && step.script.hasSuffix(".py")
          && step.outputs.allSatisfy(PipelinePath.isRepositoryRelative)
      })
    else {
      throw PipelineError.invalidManifest(
        "Acquisition entries require a Python filename, sorted unique hosts, and safe output paths"
      )
    }

    return manifest
  }
}
