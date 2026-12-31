//
//  PannableZoomableImageView.swift
//  Pokedex
//
//  Created by Daniel Byon on 6/1/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import SwiftUI
import WebKit

/// An image that supports panning and zooming.
public struct PannableZoomableImageView: UIViewRepresentable {
  let image: UIImage?

  /// Displays an optional image with pan and zoom controls.
  public init(image: UIImage?) { self.image = image }

  /// Creates the UIKit view that handles pan and zoom gestures.
  public func makeUIView(context: Context) -> WKWebView {
    let view = WKWebView()
    if let data = image?.pngData() {
      view.load(data, mimeType: "image/png", characterEncodingName: "utf8", baseURL: URL(fileURLWithPath: ""))
    }
    return view
  }

  /// Leaves the initially loaded image unchanged on subsequent updates.
  public func updateUIView(_ uiView: WKWebView, context: Context) {}
}
