//
//  AbilityCell.swift
//
//
//  Created by Daniel Byon on 10/21/22.
//

import PokedexUI
import SwiftUI

/// A list row for ability details.
public struct AbilityCell: View {
  let ability: Ability

  /// The ability label shown in the list.
  public var body: some View { Value1Cell(text: ability.name) }

  /// Displays the selected ability in a row.
  public init(ability: Ability) { self.ability = ability }
}

struct AbilityCell_Previews: PreviewProvider { static var previews: some View { AbilityCell(ability: .blaze) } }
