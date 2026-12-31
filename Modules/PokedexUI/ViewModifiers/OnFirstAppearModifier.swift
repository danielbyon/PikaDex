//
//  OnFirstAppearModifier.swift
//
//
//  Created by Daniel Byon on 9/28/22.
//

import SwiftUI

/// Runs an action once when the view first appears.
public struct OnFirstAppearModifier: ViewModifier {
  @State
  private var hasAppeared = false

  private let action: (() -> Void)?

  /// The content with an action that runs only on its first appearance.
  public func body(content: Content) -> some View {
    content.onAppear {
      guard !hasAppeared else { return }
      defer { hasAppeared = true }
      action?()
    }
  }

  /// Schedules the optional action for the view's first appearance.
  public init(perform action: (() -> Void)? = nil) { self.action = action }
}

extension View {
  /// Performs an action on the first appearance of this view.
  public func onFirstAppear(perform action: (() -> Void)? = nil) -> some View {
    return modifier(OnFirstAppearModifier(perform: action))
  }
}
