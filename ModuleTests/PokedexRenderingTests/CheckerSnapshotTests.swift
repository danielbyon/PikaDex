import PokedexPreviewSupport
import SnapshotTesting
import SwiftUI
import UIKit
import XCTest

final class CheckerSnapshotTests: XCTestCase {
    @MainActor func testDefaultCompact() throws {
        try assertImage(CheckerFixture.fireFlying.screen, .defaultCompact)
    }

    @MainActor func testWaterGroundRegularDark() throws {
        try assertImage(CheckerFixture.waterGround.screen, .waterGroundRegular,
                        size: CGSize(width: 1024, height: 768), dark: true)
    }

    @MainActor func testNarrowForms() throws {
        try assertImage(CheckerFixture.waterGround.results, .narrowForms,
                        size: CGSize(width: 320, height: 844))
    }

    @MainActor func testEarlierGenerationGrid() throws {
        try assertImage(CheckerFixture.earlierGeneration.screen, .earlierGeneration)
    }

    @MainActor func testEqualTypesEmpty() throws {
        try assertImage(CheckerFixture.equalTypes.results, .equalTypes)
    }

    @MainActor func testRetainedFailure() throws {
        try assertImage(CheckerFixture.retainedFailure.results, .retainedFailure)
    }

    @MainActor func testLargeTypeAdaptiveGrid() throws {
        try assertImage(CheckerFixture.waterGround.screen, .largeType, largeText: true)
    }

    private enum ImageReference: String {
        case defaultCompact = "dual-default-compact"
        case waterGroundRegular = "dual-water-ground-regular"
        case narrowForms = "dual-forms-narrow"
        case earlierGeneration = "dual-earlier-generation"
        case equalTypes = "dual-equal-types-empty"
        case retainedFailure = "dual-failure-retained"
        case largeType = "dual-large-type-adaptive-grid"
    }

    private enum Failure: Error {
        case environment, invalidReference(URL), mismatch(String)
    }

    @MainActor private func assertImage(
        _ view: some View, _ imageReference: ImageReference, size: CGSize = CGSize(width: 390, height: 844),
        dark: Bool = false, largeText: Bool = false
    ) throws {
        let name = imageReference.rawValue
        let environment = ProcessInfo.processInfo.environment
        let version = ProcessInfo.processInfo.operatingSystemVersion
        guard version.majorVersion == 27, version.minorVersion == 0, UIScreen.main.scale == 3,
              Locale.current.language.languageCode == "en", Locale.current.region == "US",
              Calendar.current.identifier == .gregorian, environment["TZ"] == "UTC",
              TimeZone.current.secondsFromGMT() == 0,
              !environment.keys.contains(where: { $0.contains("SNAPSHOT_TESTING_RECORD") })
        else { throw Failure.environment }

        let directory = URL(filePath: #filePath).deletingLastPathComponent().appending(path: "References")
        let reference = directory.appending(path: "\(name).image.png")
        guard reference.resolvingSymlinksInPath().path == reference.path,
              let before = try? Data(contentsOf: reference), UIImage(data: before) != nil
        else { throw Failure.invalidReference(reference) }

        let traits = UITraitCollection {
            $0.displayScale = 3
            $0.horizontalSizeClass = size.width >= 600 ? .regular : .compact
            $0.verticalSizeClass = .regular
            $0.userInterfaceStyle = dark ? .dark : .light
            $0.preferredContentSizeCategory = largeText ? .accessibilityMedium : .large
        }
        let config = ViewImageConfig(safeArea: .zero, size: size, traits: traits)
        let content = AnyView(view
            .environment(\.locale, Locale(identifier: "en_US"))
            .environment(\.calendar, Calendar(identifier: .gregorian))
            .environment(\.timeZone, .gmt)
            .environment(\.colorScheme, dark ? .dark : .light)
            .environment(\.horizontalSizeClass, size.width >= 600 ? .regular : .compact)
            .dynamicTypeSize(largeText ? .accessibility1 : .large)
            .frame(width: size.width, height: size.height)
            .background(Color(uiColor: .systemBackground)))

        // Attach the exact image that the comparison receives, including on success.
        var strategy = Snapshotting<AnyView, UIImage>.image(layout: .device(config: config), traits: traits)
        let render = strategy.snapshot
        strategy.snapshot = { value in
            render(value).map { image in
                let attachment = XCTAttachment(image: image)
                attachment.name = name
                attachment.lifetime = .keepAlways
                self.add(attachment)
                return image
            }
        }
        let failure = verifySnapshot(of: content, as: strategy, named: "image", record: .never,
                                     snapshotDirectory: directory.path, testName: name)
        XCTAssertEqual(try Data(contentsOf: reference), before)
        if let failure { throw Failure.mismatch(failure) }
    }
}
