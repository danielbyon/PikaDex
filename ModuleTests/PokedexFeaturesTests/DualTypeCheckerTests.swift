import ComposableArchitecture
import PokedexCore
@testable import PokedexFeatures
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
        await store.send(.disappeared) { $0.loading = false }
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

    @Test func missingDestinationCanBeDismissed() async {
        let row = Self.row
        var state = DualTypeChecker.State(game: .sword)
        state.rows = [row]
        state.loaded = state.selection
        let store = TestStore(initialState: state) {
            DualTypeChecker { selected in
                #expect(selected == row)
                return false
            }
        }
        await store.send(.selected(row))
        await store.receive(.destinationFailed) { $0.destinationFailed = true }
        await store.send(.dismissDestinationError) { $0.destinationFailed = false }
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
