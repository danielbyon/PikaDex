//
//  SafariView.swift
//
//
//  Created by Daniel Byon on 11/5/22.
//

import SafariServices
import SwiftUI

/// An in-app browser for an external link.
public struct SafariView: UIViewControllerRepresentable {
  /// Web address to open in Safari.
  public let url: URL
  /// Optional browser settings for the Safari controller.
  public let configuration: SFSafariViewController.Configuration?

  /// Opens the URL with an optional Safari configuration.
  public init(url: URL, configuration: SFSafariViewController.Configuration? = nil) {
    self.url = url
    self.configuration = configuration
  }

  /// Creates a Safari controller for the supplied address.
  public func makeUIViewController(context: Context) -> SFSafariViewController {
    if let configuration {
      return SFSafariViewController(url: url, configuration: configuration)
    } else {
      return SFSafariViewController(url: url)
    }
  }

  /// Handles updates to the embedded Safari controller.
  public func updateUIViewController(_ uiViewController: SFSafariViewController, context: Context) {}
}
