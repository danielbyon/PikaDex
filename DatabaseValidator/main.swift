import DatabasePipelineSupport
import Foundation

let arguments = Array(CommandLine.arguments.dropFirst())
let cacheCandidate = arguments.last == "--cache-candidate"

do {
    let expectedCount = cacheCandidate ? 7 : 6
    guard arguments.count == expectedCount,
          arguments[0] == "--database",
          arguments[2] == "--report",
          arguments[4] == "--summary",
          !cacheCandidate || arguments[6] == "--cache-candidate" else {
        throw PipelineError.usage(
            "Usage: DatabaseValidator --database <path> --report <path> --summary <path> [--cache-candidate]"
        )
    }
    let database = URL(fileURLWithPath: arguments[1])
    let reportURL = URL(fileURLWithPath: arguments[3])
    let summaryURL = URL(fileURLWithPath: arguments[5])
    let (snapshot, issues) = try cacheCandidate
        ? CanonicalSnapshotBuilder.buildCacheCandidate(databaseURL: database)
        : CanonicalSnapshotBuilder.build(databaseURL: database)
    let report = try DatabaseValidationReport(databaseRole: "candidate", snapshot: snapshot, issues: issues)
    try PipelineIO.writeJSON(report, to: reportURL)
    try PipelineIO.writeValidationSummary(report, to: summaryURL)
    guard report.passed else {
        throw cacheCandidate
            ? PipelineError.candidateRejected("Cached database failed validation with \(report.issues.count) issue(s)")
            : PipelineError.validation("Database validation failed with \(report.issues.count) issue(s)")
    }
    print("Database validation passed")
} catch let error as PipelineError {
    FileHandle.standardError.write(Data("error: \(error.description)\n".utf8))
    exit(error.exitCode)
} catch {
    FileHandle.standardError.write(Data("error: \(error.localizedDescription)\n".utf8))
    exit(cacheCandidate ? 7 : 4)
}
