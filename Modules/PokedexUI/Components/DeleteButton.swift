//
//  DeleteButton.swift
//  Pokedex
//
//  Created by Daniel Byon on 12/10/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import SwiftUI

/// Button for requesting deletion.
public struct DeleteButton: View {
  var action: () -> Void

  /// A minus button that invokes the deletion action.
  public var body: some View {
    Button(action: action) {
      Image(systemName: "minus.circle.fill").resizable().foregroundColor(Color(.systemRed))
        .frame(width: 20.0, height: 20.0).offset(x: 10.0, y: -10.0)
    }
  }

  /// Runs the action when deletion is requested.
  public init(action: @escaping () -> Void) { self.action = action }
}

struct DeleteButton_Previews: PreviewProvider { static var previews: some View { DeleteButton(action: {}) } }
