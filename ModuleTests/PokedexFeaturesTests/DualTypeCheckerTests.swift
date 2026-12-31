import ComposableArchitecture
import Foundation
import PokedexCore
@testable import PokedexFeatures
import SwiftUI
import Testing

@MainActor
@Suite struct DualTypeCheckerTests {
    @Test func defaults() {
        let state = DualTypeChecker.State(game: .national)
        #expect(state.selection.primary == .fire)
        #expect(state.selection.secondary == .flying)
        #expect(state.defense(against: .rock) == 4)
        #expect(state.defense(against: .ground) == 0)
        #expect(state.defense(against: .grass) == 0.25)
    }

    @Test func effectivenessUsesSelectedGameAndBothTypes() {
        var state = DualTypeChecker.State(game: .black)
        state.selection.primary = .steel
        #expect(state.defense(against: .ghost) == 0.5)
        state.selection.game = .national
        #expect(state.defense(against: .ghost) == 1)
        state.selection.secondary = .steel
        #expect(state.defense(against: .fire) == 4)
    }

    @Test func reversedPairSurvivesGameChange() async {
        let store = TestStore(initialState: DualTypeChecker.State(game: .sword)) {
            DualTypeChecker { _ in false }
        } withDependencies: {
            $0.typeMatches = .init { game, first, second in
                #expect(second == .fire)
                #expect(first == .fire || first == .flying)
                if game == .red { #expect(first == .flying) }
                return []
            }
        }
        await store.send(.secondaryChanged(.fire)) {
            $0.selection.secondary = .fire
            $0.generation = 1
            $0.loading = true
        }
        await store.receive(.response(1, [])) {
            $0.loaded = $0.selection
            $0.loading = false
        }
        await store.send(.primaryChanged(.flying)) {
            $0.selection.primary = .flying
            $0.generation = 2
            $0.loading = true
        }
        await store.receive(.response(2, [])) {
            $0.loaded = $0.selection
            $0.loading = false
        }
        await store.send(.gameChanged(.red)) {
            $0.selection.game = .red
            $0.generation = 3
            $0.loading = true
        }
        await store.receive(.response(3, [])) {
            $0.loaded = $0.selection
            $0.loading = false
        }
        await store.send(.gameChanged(.red))
        await store.send(.appeared)
    }

    @Test func initialRead() async {
        let store = TestStore(initialState: DualTypeChecker.State(game: .sword)) {
            DualTypeChecker { _ in false }
        } withDependencies: {
            $0.typeMatches = .init { _, _, _ in [] }
        }
        await store.send(.appeared) {
            $0.generation = 1
            $0.loading = true
        }
        await store.receive(.response(1, [])) {
            $0.loading = false
            $0.loaded = $0.selection
        }
    }

    private static let row = TypeMatch(
        game: .sword, speciesIndex: 6, ordinal: 0, number: 6,
        pokemonName: "Charizard", formName: "Charizard", primary: .fire, secondary: .flying
    )

    private enum ReadError: Error { case unavailable }

    @Test func retainedRowsCannotNavigateUntilRetrySucceeds() async {
        let row = Self.row
        var state = DualTypeChecker.State(game: .sword)
        state.rows = [row]
        state.loaded = state.selection
        let attempts = LockIsolated(0)
        let store = TestStore(initialState: state) {
            DualTypeChecker { _ in
                Issue.record("A retained result opened the wrong selection")
                return false
            }
        } withDependencies: {
            $0.typeMatches = .init { game, primary, secondary in
                #expect(game == .sword)
                #expect(primary == .flying)
                #expect(secondary == .flying)
                if attempts.withValue({ $0 += 1; return $0 }) == 1 {
                    throw ReadError.unavailable
                }
                return []
            }
        }
        await store.send(.primaryChanged(.flying)) {
            $0.selection.primary = .flying
            $0.loading = true
            $0.generation = 1
        }
        await store.receive(.response(1, nil)) {
            $0.loading = false
            $0.failed = true
        }
        await store.send(.selected(row))
        await store.send(.appeared)
        await store.send(.retry) {
            $0.loading = true
            $0.generation = 2
        }
        await store.receive(.response(2, [])) {
            $0.loading = false
            $0.failed = false
            $0.rows = []
            $0.loaded = $0.selection
        }
        #expect(attempts.value == 2)
    }

    @Test func changedSelectionResumesAfterInterruptedReadDespiteEarlierFailure() async {
        var state = DualTypeChecker.State(game: .sword)
        state.rows = [Self.row]
        state.loaded = state.selection
        let attempts = LockIsolated(0)
        let (started, signal) = AsyncStream<Void>.makeStream()
        defer { signal.finish() }
        let store = TestStore(initialState: state) {
            DualTypeChecker { _ in false }
        } withDependencies: {
            $0.typeMatches = .init { _, primary, _ in
                #expect(primary == .water)
                switch attempts.withValue({ $0 += 1; return $0 }) {
                case 1: throw ReadError.unavailable
                case 2:
                    signal.yield()
                    return try await Task<[TypeMatch], Never>.never()
                default: return []
                }
            }
        }
        await store.send(.primaryChanged(.water)) {
            $0.selection.primary = .water
            $0.loading = true
            $0.generation = 1
        }
        await store.receive(.response(1, nil)) {
            $0.loading = false
            $0.failed = true
        }
        await store.send(.secondaryChanged(.ground)) {
            $0.selection.secondary = .ground
            $0.failed = false
            $0.loading = true
            $0.generation = 2
        }
        for await _ in started { break }
        await store.send(.disappeared) {
            $0.appearance = 1
            $0.loading = false
        }
        await store.send(.appeared) {
            $0.loading = true
            $0.generation = 3
        }
        await store.receive(.response(3, [])) {
            $0.loading = false
            $0.rows = []
            $0.loaded = $0.selection
        }
        #expect(attempts.value == 3)
    }

    @Test func disappearanceAndNewRequestRejectLateResults() async {
        let (stream, continuation) = AsyncStream<Void>.makeStream()
        let store = TestStore(initialState: DualTypeChecker.State(game: .sword)) {
            DualTypeChecker { _ in false }
        } withDependencies: {
            $0.typeMatches = .init { game, _, _ in
                if game == .sword {
                    try await Task.never()
                }
                for await _ in stream { break }
                return []
            }
        }
        await store.send(.appeared) {
            $0.loading = true
            $0.generation = 1
        }
        await store.send(.disappeared) {
            $0.appearance = 1
            $0.loading = false
        }
        await store.send(.response(1, [Self.row]))
        await store.send(.appeared) {
            $0.loading = true
            $0.generation = 2
        }
        await store.send(.gameChanged(.shield)) {
            $0.selection.game = .shield
            $0.generation = 3
        }
        await store.send(.response(2, [Self.row]))
        continuation.finish()
        await store.receive(.response(3, [])) {
            $0.loading = false
            $0.loaded = $0.selection
        }
        await store.finish()
    }

    @Test func cancelledReadThatReturnsAfterSuccessCannotReplaceRows() async {
        let row = Self.row
        let (pending, signal) = AsyncStream<CheckedContinuation<Void, Never>>.makeStream()
        let cancelled = LockIsolated(false)
        let store = TestStore(initialState: DualTypeChecker.State(game: .sword)) {
            DualTypeChecker { _ in false }
        } withDependencies: {
            $0.typeMatches = .init { game, _, _ in
                guard game == .sword else { return [] }
                await withCheckedContinuation { signal.yield($0) }
                cancelled.setValue(Task.isCancelled)
                return [row]
            }
        }
        await store.send(.appeared) {
            $0.loading = true
            $0.generation = 1
        }
        var iterator = pending.makeAsyncIterator()
        let resume = await iterator.next()
        signal.finish()
        await store.send(.gameChanged(.shield)) {
            $0.selection.game = .shield
            $0.generation = 2
        }
        await store.receive(.response(2, [])) {
            $0.loading = false
            $0.loaded = $0.selection
        }
        resume?.resume()
        await store.finish()
        #expect(cancelled.value)
        #expect(store.state.rows.isEmpty)
    }

    @Test func consecutiveInitialSelectionsKeepLatestRowsAfterCancelledReadsReturn() async {
        typealias PendingRead = (
            Game,
            PokemonType,
            PokemonType,
            CheckedContinuation<[TypeMatch], Never>
        )
        let (pendingReads, signal) = AsyncStream<PendingRead>.makeStream()
        defer { signal.finish() }
        let completions = LockIsolated<[(PokemonType, PokemonType, Bool)]>([])
        let navigatedRows = LockIsolated<[TypeMatch]>([])
        let initialRow = Self.row
        let intermediateRow = TypeMatch(
            game: .sword,
            speciesIndex: 130,
            ordinal: 0,
            number: 130,
            pokemonName: "Gyarados",
            formName: "Gyarados",
            primary: .water,
            secondary: .flying
        )
        let latestRow = TypeMatch(
            game: .sword,
            speciesIndex: 423,
            ordinal: 0,
            number: 423,
            pokemonName: "Gastrodon",
            formName: "Gastrodon",
            primary: .water,
            secondary: .ground
        )
        let store = TestStore(initialState: DualTypeChecker.State(game: .sword)) {
            DualTypeChecker { row in
                navigatedRows.withValue { $0.append(row) }
                return true
            }
        } withDependencies: {
            $0.typeMatches = .init { game, primary, secondary in
                let rows: [TypeMatch] = await withCheckedContinuation { continuation in
                    signal.yield((game, primary, secondary, continuation))
                }
                completions.withValue {
                    $0.append((primary, secondary, Task.isCancelled))
                }
                return rows
            }
        }
        var requests = pendingReads.makeAsyncIterator()

        await store.send(.appeared) {
            $0.loading = true
            $0.generation = 1
        }
        guard let initialRequest = await requests.next() else {
            Issue.record("The initial type-match request did not start")
            return
        }
        #expect(initialRequest.0 == .sword)
        #expect(initialRequest.1 == .fire)
        #expect(initialRequest.2 == .flying)

        await store.send(.primaryChanged(.water)) {
            $0.selection.primary = .water
            $0.loading = true
            $0.generation = 2
        }
        guard let intermediateRequest = await requests.next() else {
            Issue.record("The first replacement type-match request did not start")
            return
        }
        #expect(intermediateRequest.0 == .sword)
        #expect(intermediateRequest.1 == .water)
        #expect(intermediateRequest.2 == .flying)

        await store.send(.secondaryChanged(.ground)) {
            $0.selection.secondary = .ground
            $0.loading = true
            $0.generation = 3
        }
        guard let latestRequest = await requests.next() else {
            Issue.record("The final replacement type-match request did not start")
            return
        }
        #expect(latestRequest.0 == .sword)
        #expect(latestRequest.1 == .water)
        #expect(latestRequest.2 == .ground)

        latestRequest.3.resume(returning: [latestRow])
        await store.receive(.response(3, [latestRow])) {
            $0.loading = false
            $0.rows = [latestRow]
            $0.loaded = $0.selection
        }

        initialRequest.3.resume(returning: [initialRow])
        intermediateRequest.3.resume(returning: [intermediateRow])
        await store.finish()

        let completedReads = completions.value
        #expect(completedReads.count == 3)
        #expect(completedReads.contains { $0.0 == .fire && $0.1 == .flying && $0.2 })
        #expect(completedReads.contains { $0.0 == .water && $0.1 == .flying && $0.2 })
        #expect(completedReads.contains { $0.0 == .water && $0.1 == .ground && !$0.2 })
        #expect(store.state.selection.primary == .water)
        #expect(store.state.selection.secondary == .ground)
        #expect(store.state.generation == 3)
        #expect(store.state.rows == [latestRow])
        #expect(store.state.loaded == store.state.selection)
        #expect(!store.state.loading)
        #expect(!store.state.failed)
        #expect(store.state.canNavigate)

        await store.send(.selected(latestRow))
        await store.send(.selected(initialRow))
        await store.finish()
        #expect(navigatedRows.value == [latestRow])
    }

    @Test func missingDestinationCanBeDismissedAndSelectedAgain() async {
        let row = Self.row
        var state = DualTypeChecker.State(game: .sword)
        state.rows = [row]
        state.loaded = state.selection
        let selections = LockIsolated<[TypeMatch]>([])
        let store = TestStore(initialState: state) {
            DualTypeChecker { selected in
                selections.withValue { rows in
                    rows.append(selected)
                    return rows.count == 2
                }
            }
        }
        await store.send(.selected(row))
        await store.receive(.destinationFailed) { $0.destinationFailed = true }
        await store.send(.dismissDestinationError) { $0.destinationFailed = false }
        await store.send(.selected(row))
        await store.finish()
        #expect(selections.value == [row, row])
    }

    @Test func checkerControlsRetryAndAcknowledgeDestinationFailure() async {
        let row = Self.row
        var state = DualTypeChecker.State(game: .sword)
        state.failed = true
        let selections = LockIsolated<[TypeMatch]>([])
        let store = Store(initialState: state) {
            DualTypeChecker { selected in
                selections.withValue { rows in
                    rows.append(selected)
                    return rows.count == 2
                }
            }
        } withDependencies: {
            $0.typeMatches = .init { game, primary, secondary in
                #expect(game == .sword)
                #expect(primary == .fire)
                #expect(secondary == .flying)
                return [row]
            }
        }
        let view = DualTypeCheckerView(store: store)
        let alert = view.destinationAlert
        #expect(alert.title == "Couldn’t open Pokémon")
        #expect(alert.label == "OK")
        #expect(alert.role == .cancel)
        #expect(!alert.isPresented.wrappedValue)
        await view.retry().finish()
        #expect(store.canNavigate)
        #expect(store.rows == [row])
        await view.select(row).finish()
        #expect(alert.isPresented.wrappedValue)
        alert.isPresented.wrappedValue = true
        #expect(store.destinationFailed)
        alert.isPresented.wrappedValue = false
        #expect(!store.destinationFailed)
        await view.select(row).finish()
        #expect(selections.value == [row, row])
        #expect(!alert.isPresented.wrappedValue)
    }

    @Test func queuedSelectionCannotOutliveCheckerAppearance() async throws {
        let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }
        let bundled = try PersistenceBootstrap.makeBundledCatalogForTesting(userDataDirectoryURL: directory)
        var opened: [TypeMatch] = []
        let session = DualTypeSession(game: .sword, stores: bundled) { row, _ in
            opened.append(row)
            return true
        }
        let view = DualTypeCheckerView(session: session)
        await session.store.send(.appeared).finish()
        let row = try #require(session.store.rows.first)
        let generation = session.store.generation
        try #require(session.store.canNavigate)

        let tap = view.select(row)
        session.store.send(.disappeared)
        await tap.finish()
        #expect(opened.isEmpty)
        #expect(!view.destinationAlert.isPresented.wrappedValue)

        // Returning before the effect runs must not revive a tap from the previous appearance.
        session.store.send(.appeared)
        let anotherTap = view.select(row)
        session.store.send(.disappeared)
        session.store.send(.appeared)
        await anotherTap.finish()
        #expect(opened.isEmpty)
        #expect(!view.destinationAlert.isPresented.wrappedValue)
        #expect(session.store.generation == generation)
        await view.select(row).finish()
        #expect(opened == [row])
    }

    @Test func queuedSelectionCannotOpenInReplacementCatalog() async throws {
        let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }
        let bundled = try PersistenceBootstrap.makeBundledCatalogForTesting(userDataDirectoryURL: directory)
        let replacement = try PersistenceBootstrap.makeInMemoryForTesting()
        var opened: [TypeMatch] = []
        let session = DualTypeSession(game: .sword, stores: bundled) { row, _ in
            opened.append(row)
            return true
        }
        await session.store.send(.appeared).finish()
        let row = try #require(session.store.rows.first)
        await session.store.send(.selected(row)).finish()
        #expect(opened == [row])

        // Replace the reader before yielding the main actor to the queued navigation effect.
        let tap = session.store.send(.selected(row))
        session.replaceStores(replacement)
        await tap.finish()
        #expect(opened == [row])
        #expect(!session.store.destinationFailed)
        await session.store.send(.disappeared).finish()
    }

    @Test func sessionRetainsTypeSelectionAcrossGameChangeWithSameCatalog() async throws {
        let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }
        let stores = try PersistenceBootstrap.makeBundledCatalogForTesting(userDataDirectoryURL: directory)
        let session = DualTypeSession(game: .sword, stores: stores) { _, _ in true }
        await session.store.send(.appeared).finish()
        let readerID = session.readerID

        await session.store.send(.primaryChanged(.water)).finish()
        await session.store.send(.secondaryChanged(.ground)).finish()
        let swordRows = session.store.rows
        #expect(!swordRows.isEmpty)
        #expect(session.store.loaded == session.store.selection)
        #expect(session.store.canNavigate)

        await session.store.send(.gameChanged(.shield)).finish()
        #expect(session.readerID == readerID)
        #expect(session.store.selection.game == .shield)
        #expect(session.store.selection.primary == .water)
        #expect(session.store.selection.secondary == .ground)
        #expect(session.store.loaded == session.store.selection)
        #expect(!session.store.rows.isEmpty)
        #expect(session.store.rows != swordRows)
        #expect(session.store.canNavigate)
    }

    @Test func sessionReadsFromReplacementCatalog() async throws {
        let directory = FileManager.default.temporaryDirectory.appending(path: UUID().uuidString)
        try FileManager.default.createDirectory(at: directory, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: directory) }
        let bundled = try PersistenceBootstrap.makeBundledCatalogForTesting(userDataDirectoryURL: directory)
        let empty = try PersistenceBootstrap.makeInMemoryForTesting()
        let session = DualTypeSession(game: .sword, stores: bundled) { _, _ in false }
        await session.store.send(.appeared).finish()
        #expect(session.readerID == ObjectIdentifier(bundled.nativeCatalog))
        #expect(!session.store.rows.isEmpty)
        session.replaceStores(bundled)
        #expect(session.selection.readerGeneration == 0)

        session.replaceStores(empty)
        #expect(session.readerID == ObjectIdentifier(empty.nativeCatalog))
        #expect(session.selection.readerGeneration == 1)
        // Re-enter with the retained session and wait for its read to finish.
        await session.store.send(.disappeared).finish()
        await session.store.send(.appeared).finish()
        #expect(session.store.loaded == session.selection)
        #expect(!session.store.failed)
        #expect(session.store.rows.isEmpty)
    }

    @Test func replacementCapturesNewReaderAndRejectsOldRows() async {
        let row = Self.row
        let current = LockIsolated<TypeMatchClient.Fetch> { _, _, _ in [row] }
        let (stream, continuation) = AsyncStream<Void>.makeStream()
        let store = TestStore(initialState: DualTypeChecker.State(game: .sword)) {
            DualTypeChecker { _ in
                Issue.record("A row from the old catalog was selected")
                return false
            }
        } withDependencies: {
            $0.typeMatches = TypeMatchClient(snapshot: { current.value })
        }
        await store.send(.appeared) {
            $0.loading = true
            $0.generation = 1
        }
        await store.receive(.response(1, [row])) {
            $0.rows = [row]
            $0.loading = false
            $0.loaded = $0.selection
        }
        current.setValue { _, _, _ in
            for await _ in stream { break }
            return []
        }
        await store.send(.readerChanged) {
            $0.selection.readerGeneration = 1
            $0.loading = true
            $0.generation = 2
        }
        await store.send(.selected(row))
        await store.send(.response(1, [row]))
        continuation.finish()
        await store.receive(.response(2, [])) {
            $0.rows = []
            $0.loading = false
            $0.loaded = $0.selection
        }
        await store.send(.selected(row))
    }

    @Test func initialErrorRequiresExplicitRetry() async {
        let attempts = LockIsolated(0)
        let store = TestStore(initialState: DualTypeChecker.State(game: .national)) {
            DualTypeChecker { _ in false }
        } withDependencies: {
            $0.typeMatches = .init { game, primary, secondary in
                #expect(game == .national)
                #expect(primary == .fire)
                #expect(secondary == .flying)
                if attempts.withValue({ $0 += 1; return $0 }) == 1 {
                    throw ReadError.unavailable
                }
                return []
            }
        }
        await store.send(.appeared) {
            $0.loading = true
            $0.generation = 1
        }
        await store.receive(.response(1, nil)) {
            $0.loading = false
            $0.failed = true
        }
        await store.send(.appeared)
        await store.send(.retry) {
            $0.loading = true
            $0.generation = 2
        }
        await store.receive(.response(2, [])) {
            $0.loading = false
            $0.failed = false
            $0.loaded = $0.selection
        }
    }
}
