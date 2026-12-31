//
//  View+Fonts.swift
//  Pokedex
//
//  Created by Daniel Byon on 2/27/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import SwiftUI

extension View {
  /// Applies the monospaced body text style.
  public func monospacedBody() -> some View { font(.system(.body, design: .monospaced)).minimumScaleFactor(0.8) }

  /// Applies the monospaced bold body text style.
  public func monospacedBoldBody() -> some View {
    font(Font.system(.body, design: .monospaced)).minimumScaleFactor(0.8).bold()
  }

  /// Applies the monospaced callout text style.
  public func monospacedCallout() -> some View { font(.system(.callout, design: .monospaced)).minimumScaleFactor(0.8) }

  /// Applies the monospaced caption text style.
  public func monospacedCaption() -> some View { font(.system(.caption, design: .monospaced)).minimumScaleFactor(0.8) }

  /// Applies the monospaced caption2 text style.
  public func monospacedCaption2() -> some View {
    font(.system(.caption2, design: .monospaced)).minimumScaleFactor(0.8)
  }

  /// Applies the monospaced footnote text style.
  public func monospacedFootnote() -> some View {
    font(.system(.footnote, design: .monospaced)).minimumScaleFactor(0.8)
  }

  /// Applies the monospaced headline text style.
  public func monospacedHeadline() -> some View {
    font(.system(.headline, design: .monospaced)).minimumScaleFactor(0.8)
  }

  /// Applies the monospaced large title text style.
  public func monospacedLargeTitle() -> some View {
    font(.system(.largeTitle, design: .monospaced)).minimumScaleFactor(0.8)
  }

  /// Applies the monospaced subheadline text style.
  public func monospacedSubheadline() -> some View {
    font(.system(.subheadline, design: .monospaced)).minimumScaleFactor(0.8)
  }

  /// Applies the monospaced title text style.
  public func monospacedTitle() -> some View { font(.system(.title, design: .monospaced)).minimumScaleFactor(0.8) }

  /// Applies the monospaced title2 text style.
  public func monospacedTitle2() -> some View { font(.system(.title2, design: .monospaced)).minimumScaleFactor(0.8) }

  /// Applies the monospaced title3 text style.
  public func monospacedTitle3() -> some View { font(.system(.title3, design: .monospaced)).minimumScaleFactor(0.8) }
}
