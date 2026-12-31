//
//  DoneButton.swift
//  Pokedex
//
//  Created by Daniel Byon on 6/5/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import SwiftUI

/// A button that runs the supplied completion action.
public struct DoneButton: View {
  let action: () -> Void

  /// A Done button wired to the completion action.
  public var body: some View { Button(action: action) { Text("Done") } }

  /// Runs the action when the user taps Done.
  public init(action: @escaping () -> Void) { self.action = action }
}

struct DoneButton_Previews: PreviewProvider {
  static var previews: some View { DoneButton { print("Button tapped!") } }
}
