//
//  HomeButton.swift
//
//
//  Created by Daniel Byon on 11/6/22.
//

import SwiftUI

/// Button for returning to the starting screen.
public struct HomeButton: View {
  @Environment(\.homeAction)
  private var homeAction

  /// A button that returns to the root screen.
  public var body: some View {
    Button {
      withAnimation { homeAction() }
    } label: {
      Image(systemName: "house").accessibilityLabel("Home")
    }
  }

  /// Creates a button for returning home.
  public init() {}
}

struct HomeButton_Previews: PreviewProvider { static var previews: some View { HomeButton() } }

private struct HomeActionKey: EnvironmentKey { static let defaultValue: @MainActor @Sendable () -> Void = {} }

extension EnvironmentValues {
  /// Action used by home buttons in the current view hierarchy.
  public var homeAction: @MainActor @Sendable () -> Void {
    get { self[HomeActionKey.self] }
    set { self[HomeActionKey.self] = newValue }
  }
}

extension View {
  /// Supplies the action used by home buttons in this view hierarchy.
  public func onHomeAction(_ action: @escaping @MainActor @Sendable () -> Void) -> some View {
    environment(\.homeAction, action)
  }
}
