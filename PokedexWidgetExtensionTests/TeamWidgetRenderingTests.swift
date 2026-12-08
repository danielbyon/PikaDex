import Foundation
import SwiftUI
import UIKit
import WidgetKit
import XCTest

@testable import PokedexCore

@MainActor
final class TeamWidgetRenderingTests: XCTestCase {

    private let canvasSize = CGSize(width: 320, height: 150)
    private let renderingScale: CGFloat = 3

    func testMediumWidgetRendersPartiallyPopulatedTeamInLightAppearance() {
        let entry = TeamEntry(
            date: Date(timeIntervalSince1970: 456),
            team: makeTeam(
                name: "Pikachu's Team",
                identifier: "00000000-0000-0000-0000-000000000131",
                pokemon: ["Pikachu", "Eevee"]
            ),
            game: "sword"
        )

        XCTAssertTrue(assertSnapshot(entry, colorScheme: .light, referenceName: "medium-partial-light"))
    }

    func testMediumWidgetRendersFullTeamInDarkAppearance() {
        let entry = TeamEntry(
            date: Date(timeIntervalSince1970: 456),
            team: makeTeam(
                name: "Kanto Partners",
                identifier: "00000000-0000-0000-0000-000000000132",
                pokemon: ["Pikachu", "Bulbasaur", "Charmander", "Squirtle", "Eevee", "Snorlax"]
            ),
            game: "shield"
        )

        XCTAssertTrue(assertSnapshot(entry, colorScheme: .dark, referenceName: "medium-full-dark"))
    }

    func testMediumWidgetRendersEmptyStateInLightAppearance() {
        let entry = TeamEntry(date: Date(timeIntervalSince1970: 456), team: nil, game: nil)

        XCTAssertNil(entry.widgetURL)
        XCTAssertTrue(
            assertSnapshot(
                entry,
                colorScheme: .light,
                referenceName: "medium-empty-light",
                verifiesRejectedReferences: true
            )
        )
    }

    private enum SnapshotVerification: Equatable {
        case matches
        case missingReference
        case unreadableReference
        case dimensionsDiffer
        case invalidImageData
        case pixelDifference(changedPixelCount: Int)
    }

    /// Renders the production widget view at a fixed medium size and compares exact sRGB pixels with a reference image.
    private func assertSnapshot(
        _ entry: TeamEntry,
        colorScheme: ColorScheme,
        referenceName: String,
        verifiesRejectedReferences: Bool = false,
        file: StaticString = #filePath,
        line: UInt = #line
    ) -> Bool {
        let view = TeamWidgetEntryView(entry: entry)
            .frame(width: canvasSize.width, height: canvasSize.height)
            // WidgetKit supplies the outer canvas; ImageRenderer needs the same background explicitly.
            .background(Color(uiColor: .systemBackground))
            .environment(\.colorScheme, colorScheme)
            .environment(\.locale, Locale(identifier: "en_US"))
            .environment(\.layoutDirection, .leftToRight)
            .environment(\.dynamicTypeSize, .large)
            .environment(\.displayScale, renderingScale)
        let renderer = ImageRenderer(content: view)
        renderer.scale = renderingScale
        renderer.isOpaque = true
        renderer.proposedSize = ProposedViewSize(width: canvasSize.width, height: canvasSize.height)

        guard let renderedImage = renderer.cgImage,
              renderedImage.width == Int(canvasSize.width * renderingScale),
              renderedImage.height == Int(canvasSize.height * renderingScale),
              let renderedData = pngData(for: renderedImage) else {
            XCTFail("The medium widget renderer did not produce the expected 960 by 450 image.", file: file, line: line)
            return false
        }

        guard let bundledReferenceURL = Bundle(for: Self.self).url(
            forResource: referenceName,
            withExtension: "png",
            subdirectory: "ReferenceImages"
        ),
        let referenceURL = referenceURL(named: referenceName),
        referenceURL.standardizedFileURL == bundledReferenceURL.standardizedFileURL else {
            attach(renderedData, named: "Rendered widget \(referenceName)")
            XCTFail("Missing committed widget snapshot reference: \(referenceName).png", file: file, line: line)
            return false
        }

        guard let referenceData = try? Data(contentsOf: referenceURL) else {
            attach(renderedData, named: "Rendered widget \(referenceName)")
            XCTFail("Unreadable committed widget snapshot reference: \(referenceName).png", file: file, line: line)
            return false
        }

        if verifiesRejectedReferences {
            XCTAssertEqual(
                verifySnapshot(renderedImage: renderedImage, referenceData: nil),
                .missingReference,
                file: file,
                line: line
            )
            guard let referenceImage = UIImage(data: referenceData)?.cgImage,
                  let alteredReference = pixelAlteredReferenceData(from: referenceImage) else {
                XCTFail("Could not create an in-memory altered widget reference for rejection testing.", file: file, line: line)
                return false
            }
            XCTAssertEqual(
                verifySnapshot(renderedImage: renderedImage, referenceData: alteredReference),
                .pixelDifference(changedPixelCount: 1),
                file: file,
                line: line
            )
        }

        let verification = verifySnapshot(renderedImage: renderedImage, referenceData: referenceData)
        guard verification == .matches else {
            attach(renderedData, named: "Rendered widget \(referenceName)")
            attach(referenceData, named: "Widget reference \(referenceName)")
            if case .pixelDifference = verification,
               let referenceImage = UIImage(data: referenceData)?.cgImage,
               let actualPixels = rgbaPixels(from: renderedImage),
               let expectedPixels = rgbaPixels(from: referenceImage) {
                let comparison = compare(actual: actualPixels, expected: expectedPixels)
                if let differenceImage = comparison.differenceImage,
                   let differenceData = pngData(for: differenceImage) {
                    attach(differenceData, named: "Widget pixel differences \(referenceName)")
                }
            }
            XCTFail("Widget snapshot \(referenceName) verification failed: \(verification).", file: file, line: line)
            return false
        }

        return true
    }

    private func verifySnapshot(
        renderedImage: CGImage,
        referenceData: Data?
    ) -> SnapshotVerification {
        guard let referenceData else { return .missingReference }
        guard let referenceImage = UIImage(data: referenceData)?.cgImage else { return .unreadableReference }
        guard referenceImage.width == renderedImage.width,
              referenceImage.height == renderedImage.height else {
            return .dimensionsDiffer
        }
        guard let actualPixels = rgbaPixels(from: renderedImage),
              let expectedPixels = rgbaPixels(from: referenceImage) else {
            return .invalidImageData
        }

        let comparison = compare(actual: actualPixels, expected: expectedPixels)
        return comparison.changedPixelCount == 0
            ? .matches
            : .pixelDifference(changedPixelCount: comparison.changedPixelCount)
    }

    private func referenceURL(named name: String) -> URL? {
        return Bundle(for: Self.self).url(
            forResource: name,
            withExtension: "png",
            subdirectory: "ReferenceImages"
        )
    }

    private func pixelAlteredReferenceData(from referenceImage: CGImage) -> Data? {
        guard var pixels = rgbaPixels(from: referenceImage),
              let opaquePixelOffset = stride(from: 0, to: pixels.count, by: 4)
                .first(where: { pixels[$0 + 3] == 255 }) else {
            return nil
        }
        pixels[opaquePixelOffset] = pixels[opaquePixelOffset] == 255 ? 0 : 255
        guard let alteredImage = cgImage(
            fromRGBA: pixels,
            width: referenceImage.width,
            height: referenceImage.height
        ) else { return nil }
        return pngData(for: alteredImage)
    }

    private func attach(_ data: Data, named name: String) {
        XCTContext.runActivity(named: name) { activity in
            let attachment = XCTAttachment(data: data, uniformTypeIdentifier: "public.png")
            attachment.name = name
            attachment.lifetime = .keepAlways
            activity.add(attachment)
        }
    }

    private func pngData(for image: CGImage) -> Data? {
        UIImage(cgImage: image).pngData()
    }

    private func rgbaPixels(from image: CGImage) -> [UInt8]? {
        let bytesPerRow = image.width * 4
        var pixels = [UInt8](repeating: 0, count: image.height * bytesPerRow)
        let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!
        let bitmapInfo = CGBitmapInfo.byteOrder32Big.union(
            CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue)
        )
        let rendered = pixels.withUnsafeMutableBytes { buffer -> Bool in
            guard let context = CGContext(
                data: buffer.baseAddress,
                width: image.width,
                height: image.height,
                bitsPerComponent: 8,
                bytesPerRow: bytesPerRow,
                space: colorSpace,
                bitmapInfo: bitmapInfo.rawValue
            ) else { return false }
            context.interpolationQuality = .none
            context.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
            return true
        }
        return rendered ? pixels : nil
    }

    private func compare(actual: [UInt8], expected: [UInt8]) -> (
        changedPixelCount: Int,
        maximumChannelDifference: Int,
        differenceImage: CGImage?
    ) {
        var changedPixelCount = 0
        var maximumChannelDifference = 0
        var differences = [UInt8](repeating: 255, count: actual.count)

        for offset in stride(from: 0, to: actual.count, by: 4) {
            var pixelChanged = false
            for channel in 0..<4 {
                let difference = abs(Int(actual[offset + channel]) - Int(expected[offset + channel]))
                maximumChannelDifference = max(maximumChannelDifference, difference)
                pixelChanged = pixelChanged || difference != 0
            }
            if pixelChanged {
                changedPixelCount += 1
                differences[offset] = 255
                differences[offset + 1] = 0
                differences[offset + 2] = 0
            } else {
                differences[offset] = 0
                differences[offset + 1] = 0
                differences[offset + 2] = 0
            }
        }

        return (
            changedPixelCount,
            maximumChannelDifference,
            cgImage(fromRGBA: differences, width: Int(canvasSize.width * renderingScale), height: Int(canvasSize.height * renderingScale))
        )
    }

    private func cgImage(fromRGBA pixels: [UInt8], width: Int, height: Int) -> CGImage? {
        var mutablePixels = pixels
        let colorSpace = CGColorSpace(name: CGColorSpace.sRGB)!
        let bitmapInfo = CGBitmapInfo.byteOrder32Big.union(
            CGBitmapInfo(rawValue: CGImageAlphaInfo.premultipliedLast.rawValue)
        )
        return mutablePixels.withUnsafeMutableBytes { buffer in
            guard let context = CGContext(
                data: buffer.baseAddress,
                width: width,
                height: height,
                bitsPerComponent: 8,
                bytesPerRow: width * 4,
                space: colorSpace,
                bitmapInfo: bitmapInfo.rawValue
            ) else { return nil }
            return context.makeImage()
        }
    }

    private func makeTeam(name: String, identifier: String, pokemon: [String]) -> Team {
        let members = zip(Team.stub1.members, pokemon).map { original, pokemonName in
            var member = original
            member.pokemon = pokemonName
            member.formName = pokemonName
            member.nickname = pokemonName
            return member
        }
        return Team(
            name: name,
            members: members,
            internalID: UUID(uuidString: identifier)!
        )
    }
}
