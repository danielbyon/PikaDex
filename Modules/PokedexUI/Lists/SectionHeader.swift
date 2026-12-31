//
//  SectionHeader.swift
//  Pokedex
//
//  Created by Daniel Byon on 11/23/19.
//  Copyright © 2019 Daniel Byon. All rights reserved.
//

import SwiftUI

/// Heading for a group of related rows.
public struct SectionHeader: View {
  /// Primary text shown in the row.
  public let text: String

  /// The text displayed above a section.
  public var body: some View { Text(text).monospacedHeadline() }

  /// Displays the given text above a section.
  public init(_ text: String) { self.text = text }
}

struct SectionHeader_Previews: PreviewProvider { static var previews: some View { SectionHeader("Hello World") } }
