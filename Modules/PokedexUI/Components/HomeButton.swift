//
//  HomeButton.swift
//  
//
//  Created by Daniel Byon on 11/6/22.
//

import SwiftUI

public struct HomeButton: View {

    @Environment(\.navigationStore) private var navigationStore

    public var body: some View {
        Button {
            Self.clearNavigation(in: navigationStore)
        } label: {
            Image(systemName: "house")
                .accessibilityLabel("Home")
        }
    }

    static func clearNavigation(in navigationStore: NavigationStore) {
        withAnimation {
            navigationStore.clear()
        }
    }

    public init() { }

}

struct HomeButton_Previews: PreviewProvider {
    static var previews: some View {
        HomeButton()
    }
}
