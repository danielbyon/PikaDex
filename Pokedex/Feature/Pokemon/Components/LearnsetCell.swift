//
//  LearnsetCell.swift
//
//
//  Created by Daniel Byon on 10/26/22.
//

import PokedexUI
import SwiftUI

/// A list row for learnset details.
public struct LearnsetCell: View {
  let move: Move
  let detailText: String?
  let game: Game

  /// The move name and available learnset details.
  public var body: some View {
    HStack {
      VStack(alignment: .leading) {
        Text(move.name).monospacedBody()
        if let detailText = detailText { Text(detailText).monospacedCaption() }
      }
      .multilineTextAlignment(.leading)
      Spacer()
      VStack(spacing: 2.0) {
        Badge(pokemonType: move.type, equalWidths: true, isSmall: true)
        Badge(moveCategory: move.category, equalWidths: true, isSmall: true)
      }
    }
    .contentShape(Rectangle())
  }

  /// Pairs a move with the details of how it is learned.
  public init(move: Move, detailText: String?, game: Game) {
    self.move = move
    self.detailText = detailText
    self.game = game
  }
}
