import AccessibilitySnapshotParser
import PokedexPreviewSupport
import SwiftUI
import UIKit
import XCTest

final class CheckerAccessibilityTests: XCTestCase {
    @MainActor func testGrassMultiplierIsPairedWithItsType() {
        let grid = elements(in: CheckerFixture.waterGround.screen)
        XCTAssertEqual(grid.filter { $0.label == "Grass" }.map(\.value), ["4x"])
    }

    @MainActor func testGhostAgainstSteelFlyingUsesSelectedGeneration() {
        let black = elements(in: CheckerFixture.earlierGeneration.screen)
        let sword = elements(in: CheckerFixture.modernGeneration.screen)
        XCTAssertEqual(black.filter { $0.label == "Ghost" }.map(\.value), ["½x"])
        XCTAssertEqual(sword.filter { $0.label == "Ghost" }.map(\.value), ["1x"])
    }

    @MainActor func testFormsAreDistinctEnabledButtons() throws {
        let rows = elements(in: CheckerFixture.waterGround.results)
        let west = try XCTUnwrap(rows.first { $0.label.contains("West Sea Form") })
        let east = try XCTUnwrap(rows.first { $0.label.contains("East Sea Form") })
        XCTAssertFalse(west.label.contains("East Sea Form"))
        XCTAssertFalse(east.label.contains("West Sea Form"))
        for row in [west, east] {
            XCTAssertTrue(row.label.contains("Gastrodon"))
            XCTAssertTrue(row.label.contains("Water"))
            XCTAssertTrue(row.label.contains("Ground"))
            XCTAssertTrue(row.traits.contains(.button))
            XCTAssertFalse(row.traits.contains(.notEnabled))
        }
    }

    @MainActor func testRecoveryControlsAndStaleRows() throws {
        let retained = elements(in: CheckerFixture.retainedFailure.results)
        let stale = try XCTUnwrap(retained.first { $0.label.contains("Charizard") })
        XCTAssertTrue(stale.traits.contains(.button))
        XCTAssertTrue(stale.traits.contains(.notEnabled))

        let initial = elements(in: CheckerFixture.initialFailure.results)
        XCTAssertFalse(initial.contains { $0.label.contains("Charizard") })
        for failure in [initial, retained] {
            XCTAssertTrue(failure.contains { $0.label.contains("Couldn’t load Pokémon") })
            let retry = try XCTUnwrap(failure.first { $0.label == "Try Again" })
            XCTAssertTrue(retry.traits.contains(.button))
            XCTAssertFalse(retry.traits.contains(.notEnabled))
        }

        let loading = elements(in: CheckerFixture.loading.results)
        XCTAssertTrue(loading.contains { $0.label.contains("Loading Pokémon") })
        XCTAssertFalse(loading.contains { $0.label == "Try Again" })
    }

    private struct Element {
        let label: String
        let value: String?
        let traits: UIAccessibilityTraits
    }

    @MainActor private func elements(in view: some View) -> [Element] {
        let controller = UIHostingController(rootView: view
            .environment(\.locale, Locale(identifier: "en_US"))
            .environment(\.horizontalSizeClass, .regular)
            .dynamicTypeSize(.large))
        let window = UIWindow(frame: CGRect(x: 0, y: 0, width: 1024, height: 768))
        window.rootViewController = controller
        window.isHidden = false
        defer { window.isHidden = true }
        window.layoutIfNeeded()
        controller.view.layoutIfNeeded()

        // Read each element before the hosting controller releases its SwiftUI hierarchy.
        let groups: [[Element]] = AccessibilityHierarchyParser().parseAccessibilityHierarchy(
            in: controller.view,
            makeElement: { _, _, source in
                [Element(label: source.accessibilityLabel ?? "", value: source.accessibilityValue,
                         traits: source.accessibilityTraits)]
            },
            makeContainer: { _, children, _ in children.flatMap { $0 } }
        )
        return groups.flatMap { $0 }
    }
}
