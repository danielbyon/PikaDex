//
//  Badge.swift
//  Pokedex
//
//  Created by Daniel Byon on 11/17/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import SwiftUI

/// A colored label for a short value or category.
public struct Badge: View {
  /// Display title for this badge.
  public let title: String
  /// Background color behind the badge title.
  public let fillColor: UIColor
  /// Whether to reserve a common width for adjacent badges.
  public let equalWidths: Bool
  /// Whether to use the compact badge layout.
  public let isSmall: Bool

  /// The label with padding that keeps badge widths consistent when requested.
  public var body: some View {
    Group {
      if equalWidths {
        Text("        ") // 8 spaces
          .titleFont(isSmall: isSmall).badgeBackground(fillColor: fillColor).overlay(titleText)
      } else {
        titleText.badgeBackground(fillColor: fillColor)
      }
    }
  }

  private var titleText: some View {
    Text(title.uppercased()).titleFont(isSmall: isSmall).foregroundColor(.white)
      .shadow(color: .black, radius: 0.5, x: 0.5, y: 0.5)
  }

  /// Creates a badge with the chosen background and sizing options.
  public init(title: String, fillColor: UIColor, equalWidths: Bool = false, isSmall: Bool = false) {
    self.title = title
    self.fillColor = fillColor
    self.equalWidths = equalWidths
    self.isSmall = isSmall
  }
}

extension Badge: Equatable {
  // Equality reads immutable stored values and remains usable outside the UI actor.
  /// Compares badge values for equality.
  nonisolated public static func == (lhs: Badge, rhs: Badge) -> Bool {
    lhs.title == rhs.title && lhs.fillColor == rhs.fillColor && lhs.equalWidths == rhs.equalWidths
      && lhs.isSmall == rhs.isSmall
  }
}

extension Badge: Hashable {
  // Hashing uses the same immutable values as equality.
  /// Hashes the fields used to compare badge values.
  nonisolated public func hash(into hasher: inout Hasher) {
    hasher.combine(title)
    hasher.combine(fillColor)
    hasher.combine(equalWidths)
    hasher.combine(isSmall)
  }
}

extension View {
  fileprivate func titleFont(isSmall: Bool) -> some View {
    font(Font.system(isSmall ? .caption : .body, design: .monospaced).bold())
  }

  fileprivate func badgeBackground(fillColor: UIColor) -> some View {
    padding(.horizontal, 5.0).padding(.vertical, 1.0)
      .background(RoundedRectangle(cornerRadius: 5.0).fill(Color(fillColor)))
  }
}

struct Badge_Previews: PreviewProvider {
  static var previews: some View { VStack(alignment: .leading) { Badge(title: "Hello World", fillColor: .blue) } }
}
