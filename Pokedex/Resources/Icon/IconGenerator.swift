//
//  IconGenerator.swift
//
//  Created by Zac White.
//  Copyright © 2020 Velos Mobile LLC / https://velosmobile.com / All rights reserved.
//

import Foundation
import SwiftUI

#if os(macOS)
  enum Idiom: String {
    case iPad = "ipad"
    case iPhone = "iphone"
    case mac = "mac"
    case marketing = "ios-marketing"
    case universal
  }

  struct IconManifest: Encodable {
    /// The Icon instances to use when generating metadata.
    let images: [GeneratedIcon]

    private enum CodingKeys: CodingKey { case images }
  }

  struct GeneratedIcon: Hashable, Encodable {
    let idiom: Idiom
    let size: CGSize
    let scale: Scale
    let placeholder: Bool

    fileprivate var filename: String? {
      guard !placeholder else { return nil }

      var fullName = "AppIcon"
      fullName.append("-\(idiom.rawValue)")
      fullName.append("-\(size.sizeString)")

      if scale != .oneX { fullName.append("@\(scale.rawValue)") }

      fullName.append(".png")

      return fullName
    }

    func hash(into hasher: inout Hasher) {
      hasher.combine(idiom)
      hasher.combine(scale)
      hasher.combine(size.width)
      hasher.combine(size.height)
    }

    enum CodingKeys: CodingKey { case idiom, size, scale, filename }

    func encode(to encoder: Encoder) throws {
      var container = encoder.container(keyedBy: CodingKeys.self)
      try container.encode(idiom.rawValue, forKey: .idiom)
      try container.encode(scale.rawValue, forKey: .scale)
      try container.encode(size.sizeString, forKey: .size)
      try container.encodeIfPresent(filename, forKey: .filename)
    }
  }

  enum Scale: String {
    case oneX = "1x"
    case twoX = "2x"
    case threeX = "3x"

    var multiplier: CGFloat {
      switch self {
      case .oneX: return 1
      case .twoX: return 2
      case .threeX: return 3
      }
    }
  }

  /// An IconSet based around a View for a given set of idioms.
  struct IconSet<Content: View>: Encodable {
    /// The View to use when generating the IconSet.
    let content: Content

    /// The Icon instances to use when generating metadata.
    let images: [GeneratedIcon]

    /// Plans the image sizes needed to render an icon for each device family.
    ///
    /// - Parameters:
    ///   - idioms: Device families to include.
    ///   - view: Artwork to render at each size.
    init(idioms: Set<Idiom>, view: Content) {
      var images: [GeneratedIcon] = []

      if idioms.contains(.iPhone) {
        images.append(contentsOf: [
          .init(
            idiom: .iPhone,
            size: CGSize(width: 20, height: 20),
            scale: .twoX,
            placeholder: !idioms.contains(.iPhone),
          ),
          .init(
            idiom: .iPhone,
            size: CGSize(width: 20, height: 20),
            scale: .threeX,
            placeholder: !idioms.contains(.iPhone),
          ),

          .init(
            idiom: .iPhone,
            size: CGSize(width: 29, height: 29),
            scale: .twoX,
            placeholder: !idioms.contains(.iPhone),
          ),
          .init(
            idiom: .iPhone,
            size: CGSize(width: 29, height: 29),
            scale: .threeX,
            placeholder: !idioms.contains(.iPhone),
          ),

          .init(
            idiom: .iPhone,
            size: CGSize(width: 40, height: 40),
            scale: .twoX,
            placeholder: !idioms.contains(.iPhone),
          ),
          .init(
            idiom: .iPhone,
            size: CGSize(width: 40, height: 40),
            scale: .threeX,
            placeholder: !idioms.contains(.iPhone),
          ),

          .init(
            idiom: .iPhone,
            size: CGSize(width: 60, height: 60),
            scale: .twoX,
            placeholder: !idioms.contains(.iPhone),
          ),
          .init(
            idiom: .iPhone,
            size: CGSize(width: 60, height: 60),
            scale: .threeX,
            placeholder: !idioms.contains(.iPhone),
          ),
        ])
      }
      if idioms.contains(.iPad) {
        images.append(contentsOf: [
          .init(
            idiom: .iPad,
            size: CGSize(width: 20, height: 20),
            scale: .oneX,
            placeholder: !idioms.contains(.iPad),
          ),
          .init(
            idiom: .iPad,
            size: CGSize(width: 20, height: 20),
            scale: .twoX,
            placeholder: !idioms.contains(.iPad),
          ),

          .init(
            idiom: .iPad,
            size: CGSize(width: 29, height: 29),
            scale: .oneX,
            placeholder: !idioms.contains(.iPad),
          ),
          .init(
            idiom: .iPad,
            size: CGSize(width: 29, height: 29),
            scale: .twoX,
            placeholder: !idioms.contains(.iPad),
          ),

          .init(
            idiom: .iPad,
            size: CGSize(width: 40, height: 40),
            scale: .oneX,
            placeholder: !idioms.contains(.iPad),
          ),
          .init(
            idiom: .iPad,
            size: CGSize(width: 40, height: 40),
            scale: .twoX,
            placeholder: !idioms.contains(.iPad),
          ),

          .init(
            idiom: .iPad,
            size: CGSize(width: 76, height: 76),
            scale: .oneX,
            placeholder: !idioms.contains(.iPad),
          ),
          .init(
            idiom: .iPad,
            size: CGSize(width: 76, height: 76),
            scale: .twoX,
            placeholder: !idioms.contains(.iPad),
          ),

          .init(
            idiom: .iPad,
            size: CGSize(width: 83.5, height: 83.5),
            scale: .twoX,
            placeholder: !idioms.contains(.iPad),
          ),
        ])
      }
      if idioms.contains(.mac) {
        images.append(contentsOf: [
          .init(idiom: .mac, size: CGSize(width: 16, height: 16), scale: .oneX, placeholder: !idioms.contains(.mac)),
          .init(idiom: .mac, size: CGSize(width: 16, height: 16), scale: .twoX, placeholder: !idioms.contains(.mac)),

          .init(idiom: .mac, size: CGSize(width: 32, height: 32), scale: .oneX, placeholder: !idioms.contains(.mac)),
          .init(idiom: .mac, size: CGSize(width: 32, height: 32), scale: .twoX, placeholder: !idioms.contains(.mac)),

          .init(
            idiom: .mac,
            size: CGSize(width: 128, height: 128),
            scale: .oneX,
            placeholder: !idioms.contains(.mac),
          ),
          .init(
            idiom: .mac,
            size: CGSize(width: 128, height: 128),
            scale: .twoX,
            placeholder: !idioms.contains(.mac),
          ),

          .init(
            idiom: .mac,
            size: CGSize(width: 256, height: 256),
            scale: .oneX,
            placeholder: !idioms.contains(.mac),
          ),
          .init(
            idiom: .mac,
            size: CGSize(width: 256, height: 256),
            scale: .twoX,
            placeholder: !idioms.contains(.mac),
          ),

          .init(
            idiom: .mac,
            size: CGSize(width: 512, height: 512),
            scale: .oneX,
            placeholder: !idioms.contains(.mac),
          ),
          .init(
            idiom: .mac,
            size: CGSize(width: 512, height: 512),
            scale: .twoX,
            placeholder: !idioms.contains(.mac),
          ),
        ])
      }
      if idioms.contains(.marketing) {
        images.append(
          .init(
            idiom: .marketing,
            size: CGSize(width: 1024, height: 1024),
            scale: .oneX,
            placeholder: !idioms.contains(.marketing),
          )
        )
      }
      if idioms.contains(.universal) {
        images.append(
          .init(
            idiom: .universal,
            size: CGSize(width: 512, height: 512),
            scale: .oneX,
            placeholder: !idioms.contains(.universal),
          )
        )
        images.append(
          .init(
            idiom: .universal,
            size: CGSize(width: 512, height: 512),
            scale: .twoX,
            placeholder: !idioms.contains(.universal),
          )
        )
        images.append(
          .init(
            idiom: .universal,
            size: CGSize(width: 512, height: 512),
            scale: .threeX,
            placeholder: !idioms.contains(.universal),
          )
        )
      }

      self.images = images
      content = view
    }

    private enum CodingKeys: CodingKey { case images }

    /// Writes each non-placeholder icon, replacing existing images with the same name.
    ///
    /// - Parameter url: Destination directory for the icon set.
    /// - Throws: A rendering or file write error if an image cannot be saved.
    func write(to url: URL) throws {
      for image in images {
        if !image.placeholder, let filename = image.filename {
          let data = try content.generateImageData(size: image.size * image.scale.multiplier)
          try data.write(to: url.appendingPathComponent(filename))
        }
      }
    }
  }

  extension CGSize {
    /// A size string suitible for putting into the size property of the Contents.json file. Ex. "83.5x83.5" or "76x76"
    var sizeString: String {
      var format: String = ""
      if width.distance(to: round(width)) < 0.001 { format.append("%.0f") } else { format.append("%.1f") }

      format.append("x")

      if height.distance(to: round(height)) < 0.001 { format.append("%.0f") } else { format.append("%.1f") }

      return String(format: format, width, height)
    }

    /// Scales a size by the right-hand-side value.
    ///
    /// - Parameters:
    ///   - lhs: Original dimensions.
    ///   - rhs: Scale factor.
    /// - Returns: The scaled width and height.
    static func * (lhs: CGSize, rhs: CGFloat) -> CGSize {
      return CGSize(width: lhs.width * rhs, height: lhs.height * rhs)
    }
  }

  enum GenerationError: Error {
    case couldNotGetImageRep
    case couldNotGeneratePNG
  }

  extension View {
    /// Generates an image from the current View.
    ///
    /// - Parameter size: Dimensions of the image to render.
    /// - Returns: PNG data for the rendered view.
    /// - Throws: A generation error if bitmap creation or PNG encoding fails.
    func generateImageData(size: CGSize) throws -> Data {
      let wrapper = NSHostingView(rootView: self)
      wrapper.frame = CGRect(origin: .zero, size: size)

      let frame = CGRect(origin: .zero, size: wrapper.convertFromBacking(wrapper.bounds.size))
      guard let bitmapRepresentation = wrapper.bitmapImageRepForCachingDisplay(in: frame) else {
        throw GenerationError.couldNotGetImageRep
      }

      bitmapRepresentation.size = wrapper.bounds.size
      wrapper.cacheDisplay(in: wrapper.bounds, to: bitmapRepresentation)

      guard let data = bitmapRepresentation.representation(using: .png, properties: [:]) else {
        throw GenerationError.couldNotGeneratePNG
      }

      return data
    }
  }

#endif
