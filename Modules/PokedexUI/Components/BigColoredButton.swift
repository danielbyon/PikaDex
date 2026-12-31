//
//  BigColoredButton.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/14/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import SwiftUI

/// A prominent button with a colored background.
public struct BigColoredButton: View {
  var icon: Image?
  let title: String
  var textColor: Color
  let fillColor: Color

  private var cornerRadius: CGFloat { 16.0 }
  private var padding: CGFloat { 16.0 }

  /// The button content on a rounded, colored background.
  public var body: some View {
    ZStack(alignment: .topLeading) {
      RoundedRectangle(cornerRadius: cornerRadius).fill(fillColor).shadow(radius: 3.0)
      HStack(alignment: .firstTextBaseline) {
        icon
        Text(title).multilineTextAlignment(.leading).shadow(radius: 0.5)
      }
      .font(.headline).foregroundColor(textColor).padding(padding)
    }
  }

  /// Sets the button's label, colors and action.
  public init(icon: Image? = nil, title: String, textColor: Color = .white, fillColor: Color) {
    self.icon = icon
    self.title = title
    self.textColor = textColor
    self.fillColor = fillColor
  }
}

struct BigColoredButton_Previews: PreviewProvider {
  static var previews: some View {
    VStack {
      BigColoredButton(title: "Hello World", fillColor: Color(.systemGray))
      BigColoredButton(title: "Hello World", fillColor: .red)
      BigColoredButton(title: "Hello World", fillColor: .blue)
    }
  }
}
