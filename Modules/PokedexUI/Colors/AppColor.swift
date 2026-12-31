//
//  AppColor.swift
//  Pokedex
//
//  Created by Daniel Byon on 5/9/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import PokedexResources
import SwiftUI

/// Named colors in the shared asset catalog.
public enum AppColor: String {
  case brown
  case green
  case gray
  case orange
  case yellow
  case teal
  case blue
  case purple
  case pink
  case red

  // Each case must have a matching asset in the shared bundle.
  // swift-format-ignore: NeverForceUnwrap
  /// UIKit color used to display this value.
  public var uiColor: UIColor { UIColor(named: "App/\(rawValue)", in: .resources, compatibleWith: nil)! }

  /// SwiftUI color used to represent the app color.
  public var color: Color { Color(uiColor) }
}
