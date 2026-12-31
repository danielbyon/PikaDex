//
//  ExternalLinksDisclaimer.swift
//
//
//  Created by Daniel Byon on 11/6/22.
//

import DesignSystem
import SwiftUI

/// Explains that external links lead to third-party sites.
public struct ExternalLinksDisclaimer: View {
  /// A notice about third-party sites linked from the app.
  public var body: some View {
    Text(
      "PikaDex is not affiliated with the content of these external websites, which may have different terms and conditions and/or privacy policies."
    )
    .monospacedFootnote()
  }

  /// Creates the notice shown alongside external links.
  public init() {}
}

struct ExternalLinksDisclaimer_Previews: PreviewProvider {
  static var previews: some View { ExternalLinksDisclaimer() }
}
