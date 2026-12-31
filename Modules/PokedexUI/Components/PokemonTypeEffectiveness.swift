//
//  PokemonTypeEffectiveness.swift
//
//
//  Created by Daniel Byon on 9/28/22.
//

import PokedexCore
import SwiftUI

/// Displays damage multipliers by type.
public struct PokemonTypeEffectiveness: View {
  private let typeViewModels: [PokemonTypeEffectivenessViewModel]

  @Environment(\.dynamicTypeSize)
  private var dynamicTypeSize

  private var minimumColumnWidth: CGFloat { dynamicTypeSize.isAccessibilitySize ? 180 : 140 }
  private var maximumColumnWidth: CGFloat { dynamicTypeSize.isAccessibilitySize ? 240 : 180 }

  /// An adaptive grid of type matchups.
  public var body: some View {
    LazyVGrid(
      columns: [GridItem(.adaptive(minimum: minimumColumnWidth, maximum: maximumColumnWidth), spacing: 8.0)],
      spacing: 8.0,
    ) {
      ForEach(typeViewModels) { viewModel in PokemonTypeEffectivenessCell(type: viewModel.type, value: viewModel.value)
      }
    }
  }

  /// Displays the chosen matchup direction for the selected types.
  public init(primaryType: PokemonType, secondaryType: PokemonType?, kind: TypeEffectiveness.Kind, game: Game) {
    typeViewModels = TypeEffectiveness(primary: primaryType, secondary: secondaryType)
      .orderedTypeValues(for: kind, generation: game.typeEffectivenessRulesGeneration)
  }
}

struct PokemonTypeEffectiveness_Previews: PreviewProvider {
  static var previews: some View {
    PreviewContainer {
      List {
        Section { PokemonTypeEffectiveness(primaryType: .fire, secondaryType: .flying, kind: .defense, game: .sword) }
        Section { PokemonTypeEffectiveness(primaryType: .electric, secondaryType: nil, kind: .offense, game: .sword) }
      }
      .listStyle(.grouped)
    }
  }
}

extension TypeEffectiveness {
  fileprivate func orderedTypeValues(
    for kind: TypeEffectiveness.Kind,
    generation: Generation,
  ) -> [PokemonTypeEffectivenessViewModel] {
    // The display order must include every type being sorted.
    // swift-format-ignore: NeverForceUnwrap
    PokemonType.allCases
      .sorted { PokemonType.allTypesByOrder.firstIndex(of: $0)! < PokemonType.allTypesByOrder.firstIndex(of: $1)! }
      .map {
        PokemonTypeEffectivenessViewModel(
          type: $0,
          value: kind == .offense ? self[offense: $0, generation] : self[defense: $0, generation],
        )
      }
  }
}

private struct PokemonTypeEffectivenessViewModel: Identifiable {
  let type: PokemonType
  let value: Double

  var id: String { type.rawValue }
}
