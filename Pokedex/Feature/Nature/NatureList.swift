//
//  NatureList.swift
//  Pokedex
//
//  Created by Daniel Byon on 4/23/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import PokedexUI
import SwiftUI

public struct NatureList: View {

    @Environment(\.dynamicTypeSize) private var dynamicTypeSize

    private var natures: [NatureCellViewModel] { Nature.all.map { .init(nature: $0) } }
    private var minimumColumnWidth: CGFloat { dynamicTypeSize.isAccessibilitySize ? 220 : 160 }

    public var body: some View {
        ScrollView {
            LazyVGrid(
                columns: [GridItem(.adaptive(minimum: minimumColumnWidth, maximum: 240), spacing: 16.0)],
                spacing: 16.0
            ) {
                ForEach(natures) { nature in
                    NatureCell(viewModel: nature)
                }
            }
            .padding()
        }
        .navigationTitle("Natures")
        .toolbar {
            ToolbarItemGroup(placement: .navigationBarLeading) {
                HomeButton()
            }
        }
    }

    public init() { }

}

struct NatureList_Previews: PreviewProvider {
    static var previews: some View {
        NatureList()
    }
}
