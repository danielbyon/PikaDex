import PokedexPreviewSupport
import SwiftUI
import PokedexUI

/// Each destination gets a new fixture so leaving a scene discards its edits.
@main
struct PlaybookApp: App {
    var body: some Scene {
        WindowGroup {
            #if DEBUG && targetEnvironment(simulator)
            if isRenderingTest {
                capture
            } else {
                gallery
            }
            #else
            gallery
            #endif
        }
    }

    #if DEBUG && targetEnvironment(simulator)
    private var isRenderingTest: Bool {
        let env = ProcessInfo.processInfo.environment
        guard env["XCTestConfigurationFilePath"] != nil ||
                env.keys.contains(where: { $0.hasPrefix("PIKADEX_CAPTURE_") }) else { return false }
        let binding = env["PIKADEX_CAPTURE_CANDIDATE"] ?? ""
        precondition(env["XCTestConfigurationFilePath"] != nil
            && UUID(uuidString: env["PIKADEX_CAPTURE_ID"] ?? "") != nil
            && binding.count == 64 && binding.allSatisfy(\.isHexDigit)
            && ["inspect", "record", "verify"].contains(env["PIKADEX_CAPTURE_MODE"] ?? ""))
        return true
    }

    @ViewBuilder private var capture: some View {
        let fixture = PresentationFixture.shared
        if let name = fixture.scenario {
            PreviewScene.view(name)
                .id(name)
                .preferredColorScheme(.light)
                .dynamicTypeSize(.large)
                .environment(\.locale, Locale(identifier: "en_US"))
                .environment(\.calendar, Calendar(identifier: .gregorian))
                .environment(\.timeZone, .gmt)
                .onAppear { fixture.mounted = name }
                .onDisappear { fixture.mounted = nil }
        } else {
            Color.clear
        }
    }
    #endif

    private var gallery: some View {
        Gallery()
    }
}

private struct Gallery: View {
    @StateObject private var navigation = NavigationStore()

    var body: some View {
        NavigationStack(path: $navigation.path) {
            List(Playbook.scenarios.sorted(), id: \.self) { name in
                NavigationLink(name, value: name)
            }
            .navigationTitle("Preview Playbook")
            .navigationDestination(for: String.self) { name in
                GalleryDestination(name: name)
                    .preferredColorScheme(name == "dual.water-ground.regular" ? .dark : .light)
                    .dynamicTypeSize(name == "dual.accessibility.compact" ? .accessibility1 : .large)
                    .id(name)
            }
        }
        .navigationStore(navigation)
    }
}

/// SwiftUI initializes the fixture once for this push, even when the gallery redraws.
private struct GalleryDestination: View {
    @MainActor private final class Fixture: ObservableObject {
        let view: AnyView
        let id = UUID()

        init(_ name: String) {
            view = PreviewScene.galleryDestination(name)
        }
    }

    @StateObject private var fixture: Fixture

    init(name: String) {
        _fixture = StateObject(wrappedValue: Fixture(name))
    }

    var body: some View {
        fixture.view
            .onAppear { print("Playbook destination appeared", fixture.id) }
            .onDisappear { print("Playbook destination disappeared", fixture.id) }
    }
}
