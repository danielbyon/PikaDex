//
//  TeamEntry.swift
//  PokedexWidgetExtension
//
//  Created by Daniel Byon on 12/8/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation
import PokedexUI
import WidgetKit

struct TeamEntry: TimelineEntry {

    let date: Date
    let teamName: String?
    let teamMemberNames: [String]
    let teamMemberSpriteNames: [String]
    let teamID: String
    let game: String?

    /// The URL attached to the widget's populated root content.
    /// Opens the Teams section using the identity represented by this entry.
    var widgetURL: URL? {
        guard teamName != nil else { return nil }
        return URL(teamID: teamID, game: game)
    }

    struct ViewModel {

        let teamName: String
        let members: [TeamMember]

        struct TeamMember {
            let name: String
            let spriteName: String
        }

    }

    init(date: Date = Date(), team: Team?, game: String?) {
        self.date = date
        self.teamName = team?.name
        self.teamMemberNames = team?.members.map { $0.pokemon } ?? []
        self.teamMemberSpriteNames = team?.members.map {
            PokemonImageNameFormatter.menuSpriteName(forPokemonName: $0.pokemon, formName: $0.formName)
        } ?? []
        self.teamID = team?.internalID.uuidString ?? ""
        self.game = game
    }

}
