//
//  Extensions.swift
//  DatabaseLoader
//
//  Created by Daniel Byon on 1/4/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation
import PokedexCore
import DatabasePipelineSupport

// MARK: - Extensions
extension Game {
    
    static func allGames(forTutoringKey key: String, generationKey: String) -> [Game] {
        key.components(separatedBy: ",").compactMap { gameKey -> Game? in
            switch generationKey {
            case "gen1": return nil
            case "gen2":
                switch gameKey {
                case "C": return .crystal
                default: fatalError(gameKey)
                }
            case "gen3":
                switch gameKey {
                case "E": return .emerald
                case "FR": return .fireRed
                case "LG": return .leafGreen
                default: fatalError(gameKey)
                }
            case "gen4":
                switch gameKey {
                case "D": return .ruby
                case "P": return .sapphire
                case "Pt": return .emerald
                case "HG": return .fireRed
                case "SS": return .leafGreen
                default: fatalError(gameKey)
                }
            case "gen5":
                switch gameKey {
                case "B": return .black
                case "W": return .white
                case "B2": return .black2
                case "W2": return .white2
                default: fatalError(gameKey)
                }
            case "gen6":
                switch gameKey {
                case "X": return .x
                case "Y": return .y
                case "OR": return .omegaRuby
                case "AS": return .alphaSapphire
                default: fatalError(gameKey)
                }
            case "gen7":
                switch gameKey {
                case "S": return .sun
                case "M": return .moon
                case "US": return .ultraSun
                case "UM": return .ultraMoon
                case "LGP": return .letsGoPikachu
                case "LGE": return .letsGoEevee
                default: fatalError(gameKey)
                }
            case "gen8":
                switch gameKey {
                case "Sw": return .sword
                case "Sh": return .shield
                case "S", "M", "US", "UM", "LGP", "LGE": return nil
                default: fatalError(gameKey)
                }
            case "gen9":
                switch gameKey {
                case "S": return .scarlet
                case "V": return .violet
                default: fatalError(gameKey)
                }
            default: fatalError(generationKey)
            }
        }
    }

    init(locationAbbreviation abbreviation: String, generation: Generation) {
        switch generation {
        case .i:
            switch abbreviation {
            case "R":
                self = .red
            case "B":
                self = .blue
            case "Y":
                self = .yellow
            default:
                fatalError()
            }
        case .ii:
            switch abbreviation {
            case "G":
                self = .gold
            case "S":
                self = .silver
            case "C":
                self = .crystal
            default:
                fatalError()
            }
        case .iii:
            switch abbreviation {
            case "R":
                self = .ruby
            case "S":
                self = .sapphire
            case "E":
                self = .emerald
            case "FR":
                self = .fireRed
            case "LG":
                self = .leafGreen
            default:
                fatalError()
            }
        case .iv:
            switch abbreviation {
            case "D":
                self = .diamond
            case "P":
                self = .pearl
            case "Pt":
                self = .platinum
            case "HG":
                self = .heartGold
            case "SS":
                self = .soulSilver
            default:
                fatalError()
            }
        case .v:
            switch abbreviation {
            case "B":
                self = .black
            case "W":
                self = .white
            case "B2":
                self = .black2
            case "W2":
                self = .white2
            default:
                fatalError()
            }
        case .vi:
            switch abbreviation {
            case "X":
                self = .x
            case "Y":
                self = .y
            case "OR":
                self = .omegaRuby
            case "AS":
                self = .alphaSapphire
            default:
                fatalError()
            }
        case .vii:
            switch abbreviation {
            case "S":
                self = .sun
            case "M":
                self = .moon
            case "US":
                self = .ultraSun
            case "UM":
                self = .ultraMoon
            case "LGP":
                self = .letsGoPikachu
            case "LGE":
                self = .letsGoEevee
            default:
                fatalError()
            }
        case .viii:
            switch abbreviation {
            case "Sw":
                self = .sword
            case "Sh":
                self = .shield
            case "BD":
                self = .brilliantDiamond
            case "SP":
                self = .shiningPearl
            case "LA":
                self = .legendsArceus
            default:
                fatalError()
            }
        case .ix:
            switch abbreviation {
            case "S":
                self = .scarlet
            case "V":
                self = .violet
            default:
                fatalError()
            }
        case .all:
            self = .national
        }
    }

}

extension Generation {

    var dictValue: String {
        switch self {
        case .i: return "Generation I"
        case .ii: return "Generation II"
        case .iii: return "Generation III"
        case .iv: return "Generation IV"
        case .v: return "Generation V"
        case .vi: return "Generation VI"
        case .vii: return "Generation VII"
        case .viii: return "Generation VIII"
        case .ix: return "Generation IX"
        case .all: return "National"
        }
    }

}

extension Game {

    init?(title: String) {
        switch title {
        case "Red": self = .red
        case "Blue": self = .blue
        case "Yellow": self = .yellow
        case "Gold": self = .gold
        case "Silver": self = .silver
        case "Crystal": self = .crystal
        case "Ruby": self = .ruby
        case "Sapphire": self = .sapphire
        case "Emerald": self = .emerald
        case "FireRed": self = .fireRed
        case "LeafGreen": self = .leafGreen
        case "Diamond": self = .diamond
        case "Pearl": self = .pearl
        case "Platinum": self = .platinum
        case "HeartGold": self = .heartGold
        case "SoulSilver": self = .soulSilver
        case "Black": self = .black
        case "White": self = .white
        case "Black 2": self = .black2
        case "White 2": self = .white2
        case "X": self = .x
        case "Y": self = .y
        case "Omega Ruby": self = .omegaRuby
        case "Alpha Sapphire": self = .alphaSapphire
        case "Sun": self = .sun
        case "Moon": self = .moon
        case "Ultra Sun": self = .ultraSun
        case "Ultra Moon": self = .ultraMoon
        case "Let's Go Pikachu": self = .letsGoPikachu
        case "Let's Go Eevee": self = .letsGoEevee
        case "Sword": self = .sword
        case "Shield": self = .shield
        case "Brilliant Diamond": self = .brilliantDiamond
        case "Shining Pearl": self = .shiningPearl
        case "Legends: Arceus": self = .legendsArceus
        case "Scarlet": self = .scarlet
        case "Violet": self = .violet
        case "National": self = .national
        default: return nil
        }
    }


}

extension Int {

    func toNSNumber() -> NSNumber {
        NSNumber(value: self)
    }

}

extension Double {

    func toNSNumber() -> NSNumber {
        NSNumber(value: self)
    }

}
