//
//  BattleAssistantTypeEffectivenessSection.swift
//  
//
//  Created by Daniel Byon on 10/26/22.
//

import PokedexUI
import SwiftUI

struct BattleAssistantTypeEffectivenessSection: View {

    let title: String
    let types: [BattleAssistantTypeEffectivenessViewModel.CellViewModel]

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var minimumColumnWidth: CGFloat { dynamicTypeSize.isAccessibilitySize ? 200 : 160 }
    private var maximumColumnWidth: CGFloat { dynamicTypeSize.isAccessibilitySize ? 260 : 200 }

    var body: some View {
        VStack(alignment: .leading) {
            Text(title)
                .monospacedBody()
            LazyVGrid(
                columns: [GridItem(.adaptive(minimum: minimumColumnWidth, maximum: maximumColumnWidth), spacing: 8.0)],
                spacing: 8.0
            ) {
                ForEach(types) { cellViewModel in
                    PokemonTypeEffectivenessCell(
                        type: cellViewModel.type,
                        value: cellViewModel.value,
                        equalWidths: true,
                        isSmall: false
                    )
                }
            }
        }
    }

}

struct BattleAssistantTypeEffectivenessSection_Previews: PreviewProvider {
    static var previews: some View {
        BattleAssistantTypeEffectivenessSection(
            title: "Recommended",
            types: [
                .init(type: .fire, value: 2.0)
            ]
        )
    }
}
