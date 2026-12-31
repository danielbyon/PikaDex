//
//  PreviewContainer.swift
//
//
//  Created by Daniel Byon on 9/20/22.
//

import SwiftUI

/// Wraps sample content for SwiftUI previews.
public struct PreviewContainer<Content: View>: View {
  private let content: Content

  /// The content wrapped for display in a preview.
  public var body: some View { content }

  /// Builds the preview content inside its container.
  public init(@ViewBuilder _ content: () -> Content) { self.content = content() }
}
