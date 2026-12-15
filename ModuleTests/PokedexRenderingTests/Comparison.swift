import AccessibilitySnapshot
import AccessibilitySnapshotParser
import CryptoKit
import MachO
import PokedexPreviewSupport
import Prefire
import PrefireVoiceOver
import SnapshotTesting
import SwiftUI
import XCTest

/// Keep the view configuration independent of Prefire's discovery and render defaults.
private struct Scenario {
    let id: String
    let size: CGSize
    let safeArea: UIEdgeInsets
    let dark: Bool
    let largeText: Bool
    let comparisons: [String]

    init(_ name: String, root: URL) throws {
        id = name
        let matrix = root.appending(path: "Scripts/Previews/scenarios.tsv")
        let rows = try String(contentsOf: matrix, encoding: .utf8).split(separator: "\n")
            .map { $0.split(separator: "\t").map(String.init) }.filter { $0.first == name }
        guard rows.count == 1, let row = rows.first, row.count == 7 else { throw Failure.inventory }
        switch row[3] {
        case "native": size = CGSize(width: 402, height: 874)
        case "compact": size = CGSize(width: 390, height: 844)
        case "narrow": size = CGSize(width: 320, height: 844)
        case "regular": size = CGSize(width: 1024, height: 768)
        case "outer": size = CGSize(width: 466, height: 678)
        case "inner": size = CGSize(width: 951, height: 669)
        default: throw Failure.inventory
        }
        safeArea = row[3] == "native" ? UIEdgeInsets(top: 62, left: 0, bottom: 34, right: 0) : ["outer", "inner"].contains(row[3])
            ? UIEdgeInsets(top: 0, left: 0, bottom: 34, right: 84) : .zero
        dark = row[4] == "dark"
        largeText = row[5] == "accessibility1"
        comparisons = row[6].components(separatedBy: ",")
    }

    @MainActor var device: DeviceConfig {
        let traits = UITraitCollection { traits in
            traits.displayScale = 3
            traits.horizontalSizeClass = size.width >= 600 ? .regular : .compact
            traits.verticalSizeClass = .regular
            traits.userInterfaceStyle = dark ? .dark : .light
            traits.preferredContentSizeCategory = largeText ? .accessibilityMedium : .large
        }
        return DeviceConfig(safeArea: safeArea, size: size, traits: traits)
    }

    @MainActor var content: some View {
        let results = ["dual.forms.narrow", "dual.accessibility.compact", "dual.equal-types.empty",
                       "dual.loading", "dual.failure.initial", "dual.failure.retained"].contains(id)
        return Group {
            PreviewScene.view(id, resultsOnly: results)
                .environment(\.locale, Locale(identifier: "en_US"))
                .environment(\.calendar, Calendar(identifier: .gregorian))
                .environment(\.timeZone, .gmt)
                .environment(\.colorScheme, dark ? .dark : .light)
                .environment(\.horizontalSizeClass, size.width >= 600 ? .regular : .compact)
                .dynamicTypeSize(largeText ? .accessibility1 : .large)
                .frame(width: size.width - safeArea.right, height: size.height - safeArea.bottom)
                .background(Color(uiColor: .systemBackground))
        }
    }

    @MainActor func snapshot() -> PrefireSnapshot<some View> {
        var snapshot = PrefireSnapshot({ content }, name: id, isScreen: true, device: device)
        snapshot.traits = device.traits
        return snapshot
    }
}

private enum Failure: Error {
    case inventory, configuration, unsafePath, emptyTranscript, incomplete, mismatch(String)
}

private func sha(_ data: Data) -> String {
    SHA256.hash(data: data).map { String(format: "%02x", $0) }.joined()
}

extension ScenariosTests {
    @MainActor func compare(_ name: String) throws {
        let env = ProcessInfo.processInfo.environment
        let root = URL(filePath: #filePath).deletingLastPathComponent().deletingLastPathComponent().deletingLastPathComponent()
        let scene = try Scenario(name, root: root)
        guard Bundle.main.bundleIdentifier == "com.danielbyon.PokedexPlaybook",
              Bundle(for: ScenariosTests.self).bundleIdentifier == "com.danielbyon.PokedexRenderingTests",
              env["XCTestConfigurationFilePath"] != nil,
              let token = env["PIKADEX_CAPTURE_ID"], UUID(uuidString: token) != nil,
              let candidate = env["PIKADEX_CAPTURE_CANDIDATE"], candidate.count == 64,
              let mode = env["PIKADEX_CAPTURE_MODE"], ["verify", "inspect", "record"].contains(mode),
              !env.keys.contains(where: { $0.contains("SNAPSHOT_TESTING_RECORD") || $0.contains("PREFIRE_RENDER") })
        else { throw Failure.configuration }
        let output = root.appending(path: "build/qualification/rendering/\(token)/outputs", directoryHint: .isDirectory)
        guard output.resolvingSymlinksInPath().path == output.path,
              FileManager.default.fileExists(atPath: output.path) else { throw Failure.unsafePath }
        let version = ProcessInfo.processInfo.operatingSystemVersion
        guard version.majorVersion == 27, version.minorVersion == 0, UIScreen.main.scale == 3 else {
            throw Failure.configuration
        }
        var images = [String: String]()
        for index in 0..<_dyld_image_count() {
            guard let pointer = _dyld_get_image_name(index) else { throw Failure.configuration }
            let path = String(cString: pointer)
            let product = path.contains("/PokedexPlaybook.app/") || path.contains("/Build/Products/")
            images[path] = product ? sha(try Data(contentsOf: URL(filePath: path), options: .mappedIfSafe)) : ""
        }
        try JSONEncoder().encode(images).write(to: output.appending(path: name + ".runtime.json"), options: .withoutOverwriting)
        let animations = UIView.areAnimationsEnabled
        defer { UIView.setAnimationsEnabled(animations) }
        let session = PrefireSnapshotSession(device: scene.device, render: nil)
        session.prepareEnvironment()
        let direct = name == "dual.destination.failure"
        let locale = Locale.current
        guard locale.language.languageCode == "en", locale.region == "US",
              Calendar.current.identifier == .gregorian, env["TZ"] == "UTC",
              TimeZone.current.secondsFromGMT() == 0 else { throw Failure.configuration }
        print("Rendering environment", name, locale.identifier, Calendar.current.identifier, env["TZ"] ?? "")
        let directory = root.appending(path: "ModuleTests/PokedexRenderingTests/References")
        var completed: [String] = []

        func evaluate<Value, Format>(_ value: Value, _ strategy: Snapshotting<Value, Format>,
                                     _ kind: String) throws {
            let key = name.replacingOccurrences(of: ".", with: "-")
            let filename = "\(key).\(kind).\(try XCTUnwrap(strategy.pathExtension))"
            let reference = directory.appending(path: filename)
            let target = output.appending(path: filename)
            guard scene.comparisons.contains(kind), !completed.contains(kind),
                  !FileManager.default.fileExists(atPath: target.path) else { throw Failure.incomplete }
            if mode == "verify" {
                guard reference.resolvingSymlinksInPath().path == reference.path else { throw Failure.unsafePath }
                let before = try Data(contentsOf: reference)
                if let error = verifySnapshot(of: value, as: strategy, named: kind, record: .never,
                                              snapshotDirectory: directory.path, testName: key) {
                    throw Failure.mismatch(error)
                }
                guard try Data(contentsOf: reference) == before else { throw Failure.incomplete }
                let receipt = ["run": token, "candidate": candidate, "scenario": name, "strategy": kind,
                               "test": self.name, "reference": filename, "sha256": sha(before)]
                try JSONEncoder().encode(receipt).write(to: target.appendingPathExtension("json"), options: .withoutOverwriting)
            } else {
                let ready = XCTestExpectation(description: filename)
                var bytes: Data?
                strategy.snapshot(value).run { result in
                    bytes = strategy.diffing.toData(result)
                    ready.fulfill()
                }
                guard XCTWaiter.wait(for: [ready], timeout: 5) == .completed, let bytes, !bytes.isEmpty else {
                    throw Failure.incomplete
                }
                try bytes.write(to: target, options: .withoutOverwriting)
            }
            completed.append(kind)
        }

        if direct {
            let (control, negative) = try scene.presentation(alert: false)
            let (image, text) = try scene.presentation(alert: true)
            let controlData = try XCTUnwrap(control.pngData())
            let alertData = try XCTUnwrap(image.pngData())
            guard controlData != alertData, scene.differs(control, image) else { throw Failure.incomplete }
            for (file, bytes) in [("native-control.png", controlData), ("native-alert.png", alertData),
                                  ("native-control.txt", Data(negative.utf8)), ("native-alert.txt", Data(text.utf8))] {
                try bytes.write(to: output.appending(path: file), options: .withoutOverwriting)
            }
            let metadata = ["candidate": candidate, "run": token, "scenario": name, "control": "dual.default.compact",
                            "geometry": "402x874@3", "insets": "62,0,34,0", "appearance": "light",
                            "locale": "en_US", "typeSize": "large", "alertSHA256": sha(alertData),
                            "controlSHA256": sha(controlData)]
            try JSONEncoder().encode(metadata).write(to: output.appending(path: "native.json"), options: .withoutOverwriting)
            try evaluate(image, .image, "image")
            try evaluate(text, .lines, "text")
            guard completed == scene.comparisons else { throw Failure.incomplete }
            return
        }
        // Use the same Prefire capture and SnapshotTesting strategy in all three modes.
        print("Capture phase", name, "Prefire")
        let capture = try session.capture(scene.snapshot())
        print("Capture phase", name, "image")
        let config = ViewImageConfig(safeArea: scene.safeArea, size: scene.size, traits: scene.device.traits)
        try evaluate(capture.view, .image(layout: .device(config: config), traits: config.traits), "image")
        if scene.comparisons.contains("text") || scene.comparisons.contains("accessibility") {
            print("Capture phase", name, "VoiceOver")
            let transcript = try capture.voiceOverTranscript(elements: { view in
                let groups: [[VoiceOverTranscript.Element]] = AccessibilityHierarchyParser()
                    .parseAccessibilityHierarchy(in: view, makeElement: { element, index, object in
                        [.init(traversalIndex: index, source: object, spokenDescription: element.description,
                               hint: element.hint, customActions: element.customActions,
                               customContent: element.customContent.map {
                                   .init(label: $0.label, value: $0.value, isImportant: $0.isImportant)
                               }, customRotors: element.customRotors.map {
                                   .init(name: $0.name, resultCount: $0.resultMarkers.count)
                               }, language: element.accessibilityLanguage)]
                    }, makeContainer: { _, children, _ in children.flatMap { $0 } })
                return groups.flatMap { $0 }
            })
            guard !transcript.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty else { throw Failure.emptyTranscript }
            if scene.comparisons.contains("text") { try evaluate(transcript, .lines, "text") }
            if scene.comparisons.contains("accessibility") {
                print("Capture phase", name, "accessibility")
                let controller = capture.accessibilityController()
                controller.view.frame = CGRect(origin: .zero, size: scene.size)
                controller.view.layoutIfNeeded()
                try evaluate(controller, .accessibilityImage(shouldRunInHostApplication: false), "accessibility")
            }
        }
        print("Capture phase", name, "complete")
        guard completed == scene.comparisons else { throw Failure.incomplete }
    }
}

private extension Scenario {
    /// Reject small rendering noise before emitting any comparison or recording the pair.
    func differs(_ control: UIImage, _ alert: UIImage) -> Bool {
        // UIKit may choose a wide color or extended-range backing store. Normalize only
        // the comparison buffers, preserving the original full-resolution captures.
        let width = 1206, height = 2622
        func luminance(_ image: UIImage) -> CGContext? {
            guard let input = image.cgImage, input.width == width, input.height == height,
                  let context = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8,
                                          bytesPerRow: width, space: CGColorSpaceCreateDeviceGray(),
                                          bitmapInfo: CGImageAlphaInfo.none.rawValue) else { return nil }
            context.draw(input, in: CGRect(x: 0, y: 0, width: width, height: height))
            return context
        }
        guard let a = luminance(control), let b = luminance(alert),
              let x = a.data?.assumingMemoryBound(to: UInt8.self),
              let y = b.data?.assumingMemoryBound(to: UInt8.self) else { return false }
        return withExtendedLifetime((a, b)) {
            var changed = 0
            for i in 0..<(width * height) where abs(Int(x[i]) - Int(y[i])) >= 10 {
                changed += 1
            }
            print("Native changed pixels", changed)
            return changed > width * height / 100
        }
    }

    /// A SwiftUI alert is presented above the hosting view. Read and draw that same window.
    @MainActor func presentation(alert expectsAlert: Bool) throws -> (UIImage, String) {
        let name = expectsAlert ? id : "dual.default.compact"
        let clock = ProcessInfo.processInfo
        func windows() -> [UIWindow] {
            UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
                .filter { $0.activationState == .foregroundActive }.compactMap(\.keyWindow)
        }
        let end = clock.systemUptime + 3
        while windows().isEmpty && clock.systemUptime < end {
            RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.05))
        }
        guard windows().count == 1, let window = windows().first,
              let scene = window.windowScene, let root = window.rootViewController,
              root.view.window === window, root.presentedViewController == nil else { throw Failure.configuration }
        let fixture = PresentationFixture.shared
        guard fixture.scenario == nil, fixture.mounted == nil else { throw Failure.configuration }
        UIView.setAnimationsEnabled(true)
        fixture.scenario = name
        defer { fixture.scenario = nil }
        func waitForSurface(alert expectsAlert: Bool) throws -> String {
            let title = "Couldn’t open Pokémon"
            let deadline = ProcessInfo.processInfo.systemUptime + 3
            var last = ""
            var observed = ""
            repeat {
                CATransaction.flush()
                RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.05))
                window.layoutIfNeeded()
                var front: UIViewController = root
                while let presented = front.presentedViewController { front = presented }
                let alert = front as? UIAlertController
                let view = front.view!
                let elements = AccessibilityHierarchyParser().parseAccessibilityHierarchy(in: view).flattenToElements()
                let text = elements.map(\.description).joined(separator: "\n")
                let hasAction = elements.contains { $0.label == "OK" && $0.description.lowercased().contains("button") }
                let frame = view.convert(view.bounds, to: window)
                let ready = fixture.mounted == name && scene.activationState == .foregroundActive && window.isKeyWindow
                    && !window.isHidden && view.window === window && !view.isHidden && view.alpha == 1
                    && !front.isBeingPresented && !front.isBeingDismissed && front.transitionCoordinator == nil
                    && root.transitionCoordinator == nil && window.bounds.contains(frame)
                let valid = expectsAlert
                    ? alert?.preferredStyle == .alert && alert?.title == title && alert?.actions.count == 1
                        && alert?.actions.first?.title == "OK" && alert?.actions.first?.isEnabled == true
                        && text.contains(title) && hasAction && !text.contains("Charizard")
                    : front === root && !text.contains(title) && !hasAction && text.contains("Charizard")
                observed = "front=\(type(of: front)) frame=\(frame) ready=\(ready) valid=\(valid) attached=\(view.window === window) transition=\(front.transitionCoordinator != nil) text=\(text)"
                if ready && valid && last == text && !text.isEmpty {
                    print("Stable surface", name, observed)
                    return text
                }
                last = ready && valid ? text : ""
            } while ProcessInfo.processInfo.systemUptime < deadline
            print("Surface unavailable", id, observed)
            throw Failure.incomplete
        }

        let text = try waitForSurface(alert: expectsAlert)
        let traits = window.traitCollection
        print("Native geometry", name, window.bounds, window.safeAreaInsets, scene.screen.scale,
              traits.userInterfaceStyle.rawValue, traits.preferredContentSizeCategory, Locale.current.identifier)
        guard window.bounds.size == size, window.safeAreaInsets == safeArea, scene.screen.scale == 3,
              traits.userInterfaceStyle == .light, traits.preferredContentSizeCategory == .large,
              Locale.current.language.languageCode == "en", Locale.current.region == "US" else {
            throw Failure.mismatch("Native environment")
        }
        var drawn = false
        let image = UIGraphicsImageRenderer(bounds: window.bounds).image { _ in
            drawn = window.drawHierarchy(in: window.bounds, afterScreenUpdates: true)
        }
        guard drawn, window.isKeyWindow, scene.activationState == .foregroundActive else { throw Failure.incomplete }
        guard image.size == size, image.scale == 3 else { throw Failure.incomplete }
        fixture.scenario = nil
        let reset = clock.systemUptime + 3
        while (fixture.mounted != nil || root.presentedViewController != nil) && clock.systemUptime < reset {
            RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.05))
        }
        guard fixture.mounted == nil, root.presentedViewController == nil else { throw Failure.incomplete }
        return (image, text)
    }
}
