//
//  LocationCell.swift
//
//
//  Created by Daniel Byon on 10/17/22.
//

import SwiftUI

/// A list row for location details.
public struct LocationCell: View {
  let location: Location

  /// The location label shown in the list.
  public var body: some View { Text(location.name).monospacedBody() }

  /// Shows the selected location in a list.
  public init(location: Location) { self.location = location }
}

struct LocationCell_Previews: PreviewProvider { static var previews: some View { LocationCell(location: .galarMine) } }
