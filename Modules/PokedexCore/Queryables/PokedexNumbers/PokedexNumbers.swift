//
//  PokedexNumbers.swift
//
//
//  Created by Daniel Byon on 9/19/22.
//

import Foundation

/// National and regional numbers assigned to one species.
public struct PokedexNumbers {
  /// Species number in the National Pokédex.
  public let national: Int
  /// Species number in the Kanto Pokédex.
  public let kanto: Int?
  /// Species number in the Johto Pokédex.
  public let johto: Int?
  /// Species number in the Hoenn Pokédex.
  public let hoenn: Int?
  /// Species number in the Sinnoh Pokédex.
  public let sinnoh: Int?
  /// Species number in the New Johto Pokédex.
  public let newJohto: Int?
  /// Species number in the Unova Pokédex.
  public let unova: Int?
  /// Species number in the New Unova Pokédex.
  public let newUnova: Int?
  /// Species number in the Central Kalos Pokédex.
  public let centralKalos: Int?
  /// Species number in the Coastal Kalos Pokédex.
  public let coastalKalos: Int?
  /// Species number in the Mountain Kalos Pokédex.
  public let mountainKalos: Int?
  /// Species number in the New Hoenn Pokédex.
  public let newHoenn: Int?
  /// Species number in the Alola Pokédex.
  public let alola: Int?
  /// Species number in the Melemele Pokédex.
  public let melemele: Int?
  /// Species number in the Akala Pokédex.
  public let akala: Int?
  /// Species number in the Ulaula Pokédex.
  public let ulaula: Int?
  /// Species number in the Poni Pokédex.
  public let poni: Int?
  /// Species number in the Ultra Alola Pokédex.
  public let ultraAlola: Int?
  /// Species number in the Ultra Melemele Pokédex.
  public let ultraMelemele: Int?
  /// Species number in the Ultra Akala Pokédex.
  public let ultraAkala: Int?
  /// Species number in the Ultra Ulaula Pokédex.
  public let ultraUlaula: Int?
  /// Species number in the Ultra Poni Pokédex.
  public let ultraPoni: Int?
  /// Species number in the Let’s Go Kanto Pokédex.
  public let letsGoKanto: Int?
  /// Species number in the Galar Pokédex.
  public let galar: Int?
  /// Species number in the Isle of Armor Pokédex.
  public let isleOfArmor: Int?
  /// Species number in the Crown Tundra Pokédex.
  public let crownTundra: Int?
  /// Species number in the Hisui Pokédex.
  public let hisui: Int?
  /// Species number in the Paldea Pokédex.
  public let paldea: Int?
  /// Species number in the Kitakami Pokédex.
  public let kitakami: Int?
  /// Species number in the Blueberry Pokédex.
  public let blueberry: Int?

  /// Associates a National number with any regional numbers.
  public init(
    national: Int,
    kanto: Int? = nil,
    johto: Int? = nil,
    hoenn: Int? = nil,
    sinnoh: Int? = nil,
    newJohto: Int? = nil,
    unova: Int? = nil,
    newUnova: Int? = nil,
    centralKalos: Int? = nil,
    coastalKalos: Int? = nil,
    mountainKalos: Int? = nil,
    newHoenn: Int? = nil,
    alola: Int? = nil,
    melemele: Int? = nil,
    akala: Int? = nil,
    ulaula: Int? = nil,
    poni: Int? = nil,
    ultraAlola: Int? = nil,
    ultraMelemele: Int? = nil,
    ultraAkala: Int? = nil,
    ultraUlaula: Int? = nil,
    ultraPoni: Int? = nil,
    letsGoKanto: Int? = nil,
    galar: Int? = nil,
    isleOfArmor: Int? = nil,
    crownTundra: Int? = nil,
    hisui: Int? = nil,
    paldea: Int? = nil,
    kitakami: Int? = nil,
    blueberry: Int? = nil,
  ) {
    self.national = national
    self.kanto = kanto
    self.johto = johto
    self.hoenn = hoenn
    self.sinnoh = sinnoh
    self.newJohto = newJohto
    self.unova = unova
    self.newUnova = newUnova
    self.centralKalos = centralKalos
    self.coastalKalos = coastalKalos
    self.mountainKalos = mountainKalos
    self.newHoenn = newHoenn
    self.alola = alola
    self.melemele = melemele
    self.akala = akala
    self.ulaula = ulaula
    self.poni = poni
    self.ultraAlola = ultraAlola
    self.ultraMelemele = ultraMelemele
    self.ultraAkala = ultraAkala
    self.ultraUlaula = ultraUlaula
    self.ultraPoni = ultraPoni
    self.letsGoKanto = letsGoKanto
    self.galar = galar
    self.isleOfArmor = isleOfArmor
    self.crownTundra = crownTundra
    self.hisui = hisui
    self.paldea = paldea
    self.kitakami = kitakami
    self.blueberry = blueberry
  }

  /// Reads National and regional numbers from the stored record.
  public init(pokedexNumbers: StoredPokedexNumbers) {
    self.national = pokedexNumbers.national
    self.kanto = pokedexNumbers.kanto
    self.johto = pokedexNumbers.johto
    self.hoenn = pokedexNumbers.hoenn
    self.sinnoh = pokedexNumbers.sinnoh
    self.newJohto = pokedexNumbers.newJohto
    self.unova = pokedexNumbers.unova
    self.newUnova = pokedexNumbers.newUnova
    self.centralKalos = pokedexNumbers.centralKalos
    self.coastalKalos = pokedexNumbers.coastalKalos
    self.mountainKalos = pokedexNumbers.mountainKalos
    self.newHoenn = pokedexNumbers.newHoenn
    self.alola = pokedexNumbers.alola
    self.melemele = pokedexNumbers.melemele
    self.akala = pokedexNumbers.akala
    self.ulaula = pokedexNumbers.ulaula
    self.poni = pokedexNumbers.poni
    self.ultraAlola = pokedexNumbers.ultraAlola
    self.ultraMelemele = pokedexNumbers.ultraMelemele
    self.ultraAkala = pokedexNumbers.ultraAkala
    self.ultraUlaula = pokedexNumbers.ultraUlaula
    self.ultraPoni = pokedexNumbers.ultraPoni
    self.letsGoKanto = pokedexNumbers.letsGoKanto
    self.galar = pokedexNumbers.galar
    self.isleOfArmor = pokedexNumbers.isleOfArmor
    self.crownTundra = pokedexNumbers.crownTundra
    self.hisui = pokedexNumbers.hisui
    self.paldea = pokedexNumbers.paldea
    self.kitakami = pokedexNumbers.kitakami
    self.blueberry = pokedexNumbers.blueberry
  }
}

extension PokedexNumbers: Codable {}

extension PokedexNumbers: Hashable {}

extension PokedexNumbers {
  subscript(pokedex: Pokedex) -> Int { number(for: pokedex) }

  /// Returns the number assigned by the requested Pokédex.
  public func number(for pokedex: Pokedex) -> Int {
    switch pokedex {
    case .national: return national
    case .kanto: return kanto ?? 0
    case .johto: return johto ?? 0
    case .hoenn: return hoenn ?? 0
    case .sinnoh: return sinnoh ?? 0
    case .newJohto: return newJohto ?? 0
    case .unova: return unova ?? 0
    case .newUnova: return newUnova ?? 0
    case .centralKalos: return centralKalos ?? 0
    case .coastalKalos: return coastalKalos ?? 0
    case .mountainKalos: return mountainKalos ?? 0
    case .newHoenn: return newHoenn ?? 0
    case .alola: return alola ?? 0
    case .melemele: return melemele ?? 0
    case .akala: return akala ?? 0
    case .ulaula: return ulaula ?? 0
    case .poni: return poni ?? 0
    case .ultraAlola: return ultraAlola ?? 0
    case .ultraMelemele: return ultraMelemele ?? 0
    case .ultraAkala: return ultraAkala ?? 0
    case .ultraUlaula: return ultraUlaula ?? 0
    case .ultraPoni: return ultraPoni ?? 0
    case .letsGoKanto: return letsGoKanto ?? 0
    case .galar: return galar ?? 0
    case .isleOfArmor: return isleOfArmor ?? 0
    case .crownTundra: return crownTundra ?? 0
    case .hisui: return hisui ?? 0
    case .paldea: return paldea ?? 0
    case .kitakami: return kitakami ?? 0
    case .blueberry: return blueberry ?? 0
    }
  }

  /// Formats the species number for the selected Pokédex.
  public func formattedNumber(for pokedex: Pokedex) -> String {
    PokedexNumberFormat.pokemonIndex.format(number(for: pokedex))
  }
}
