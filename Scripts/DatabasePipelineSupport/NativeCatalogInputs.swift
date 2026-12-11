import Foundation
import PokedexCore

/// Both writers use these values before legacy-only families attach their relationships.
/// Species without a form stay available to the legacy loader until its cleanup pass.
public struct CatalogReferenceInputs {
    public struct AbilityInput {
        public let ability: NativeAbility
        public let descriptions: [Game: String]
    }

    public struct FormInput {
        public let form: NativePokemonForm
        public let baseStats: NativeFormStats
        public let evYield: NativeFormStats
        public let slots: [NativeFormAbility]
    }

    public struct PokemonInput {
        public let pokemon: NativePokemon
        public let game: Game
        public let forms: [FormInput]
    }

    public let abilities: [AbilityInput]
    public let pokemon: [PokemonInput]
    public let numbersBySpecies: [Int: [String: Int]]

    public init(loader: Helper) throws {
        let abilities = try Self.readAbilities(loader)
        self.abilities = abilities
        let byName = Dictionary(grouping: abilities, by: { sanitizedName($0.ability.name) })
        guard byName.values.allSatisfy({ $0.count == 1 }) else {
            throw PipelineError.generation("Ambiguous normalized ability name")
        }
        numbersBySpecies = try Self.readNumbers(loader)
        let gamesByTitle = Dictionary(uniqueKeysWithValues: Game.allCases.map { (sanitizedName($0.title), $0) })
        var formsBySpecies: [Int: [Game: [[String: String]]]] = [:]
        for input in loader.loadTSV(from: "Research/PokemonForms.tsv") {
            let title = try input.required("game")
            guard let game = gamesByTitle[sanitizedName(title)] else {
                throw PipelineError.generation("Unknown form dataset \(title)")
            }
            formsBySpecies[try input.integer("number"), default: [:]][game, default: []].append(input)
        }
        var result: [PokemonInput] = []
        var nextFormID = 1
        var species = Set<Int>()
        for input in loader.loadTSV(from: "Research/Pokemon.tsv") {
            let index = try input.integer("number")
            guard species.insert(index).inserted else { throw PipelineError.generation("Duplicate species \(index)") }
            let name = try input.required("name")
            let canonical = name.normalizedForSearch
            guard let level = LevelingRate(dictValue: try input.required("levelingRate")) else {
                throw PipelineError.generation("Unknown leveling rate for \(name)")
            }
            let groups = try ["eggGroup1", "eggGroup2"].compactMap { column -> String? in
                guard let value = input.optional(column) else { return nil }
                guard let group = EggGroup(dictValue: value) else { throw PipelineError.generation("Unknown egg group \(value)") }
                return group.rawValue
            }
            let generation = try input.generation("introduced")
            let types = try input.pokemonTypes()
            let formsByGame = formsBySpecies.removeValue(forKey: index) ?? [:]
            for game in Game.allCases {
                let id = result.count + 1
                var forms: [FormInput] = []
                for (ordinal, row) in (formsByGame[game] ?? []).enumerated() {
                    let form = try Self.readForm(row, game: game, pokemonID: id, id: nextFormID, ordinal: ordinal, abilities: byName)
                    forms.append(form)
                    nextFormID += 1
                }
                let sprite = forms.first.map {
                    PokemonImageNameFormatter.menuSpriteName(forPokemonName: name, formName: $0.form.name, index: index)
                } ?? ""
                let pokemon = try NativePokemon(
                    id: id, dataset: game.rawValue, speciesIndex: index, name: name, canonicalName: canonical,
                    generationIntroduced: generation.rawValue, overallPrimaryType: types.primary.rawValue,
                    overallSecondaryType: types.secondary?.rawValue, catchRate: input.integer("catchRate"),
                    levelingRate: level.rawValue, maleRatio: input.optional("maleRatio").map { try input.decimal($0, column: "maleRatio") },
                    eggGroups: groups.joined(separator: ","), bulbapediaURL: input.url("bulbapediaURL"),
                    pokemonDBURL: input.url("pokemonDBURL"), formCount: forms.count, spriteName: sprite
                )
                result.append(PokemonInput(pokemon: pokemon, game: game, forms: forms))
            }
        }
        guard formsBySpecies.isEmpty, numbersBySpecies.keys.allSatisfy(species.contains) else {
            throw PipelineError.generation("Form or Pokédex number references an unknown species")
        }
        pokemon = result
    }

    private static func readForm(
        _ input: [String: String], game: Game, pokemonID: Int, id: Int, ordinal: Int,
        abilities: [String: [AbilityInput]]
    ) throws -> FormInput {
        let types = try input.pokemonTypes()
        let colorValue = try input.required("color").lowercased()
        guard let color = PokemonColor(rawValue: colorValue) else {
            throw PipelineError.generation("Unknown Pokémon color \(colorValue)")
        }
        let form = try NativePokemonForm(
            id: id, pokemonID: pokemonID, ordinal: ordinal, name: input.required("formName"),
            familyName: input.required("familyName"), species: input.required("species"),
            pokedexEntry: input.required("pokedexEntry").removingQuotes(),
            primaryType: types.primary.rawValue, secondaryType: types.secondary?.rawValue,
            heightInMeters: input.decimal(input.required("height"), column: "height"),
            weightInKilograms: input.decimal(input.required("weight"), column: "weight"),
            color: color.rawValue, baseFriendship: input.integer("baseFriendship"),
            baseExperienceYield: input.integer("baseXPYield")
        )
        func stats(_ prefix: String, role: String) throws -> NativeFormStats {
            try NativeFormStats(formID: id, role: role, hp: input.integer(prefix + "HP"),
                                attack: input.integer(prefix + "ATK"), defense: input.integer(prefix + "DEF"),
                                specialAttack: input.integer(prefix + "SATK"), specialDefense: input.integer(prefix + "SDEF"),
                                speed: input.integer(prefix + "SPD"))
        }
        let slots = try ["primary", "secondary", "hidden"].compactMap { role -> NativeFormAbility? in
            let column = "ability" + role.capitalized
            let value = role == "primary" ? try input.required(column) : input.optional(column)
            guard let name = value else { return nil }
            guard let target = abilities[sanitizedName(name)]?.first?.ability else {
                throw PipelineError.generation("Unknown \(role) ability \(name) on \(form.name)")
            }
            // Games without ability mechanics still retain the reviewed form relationship.
            if game.hasAbilities, let generation = game.metadata?.generation,
               target.generationIntroduced > generation.rawValue { return nil }
            return NativeFormAbility(formID: id, role: role, abilityName: target.name)
        }
        return try FormInput(form: form, baseStats: stats("base", role: "baseStats"),
                             evYield: stats("ev", role: "evYield"), slots: slots)
    }

    private static func readAbilities(_ loader: Helper) throws -> [AbilityInput] {
        let links = loader.loadExternalLinksTSV(from: "Research/AbilityExternalLinks.tsv")
        let decoder = JSONDecoder()
        func descriptions(_ path: String) throws -> [String: [String: String]] {
            try decoder.decode([String: [String: String]].self, from: loader.loadJSONData(from: path))
        }
        let merged = try descriptions("Data/Abilities.json").merging(descriptions("Research/AbilitiesGeneration9.json")) { _, supplement in supplement }
        return try merged.sorted { $0.key < $1.key }.map { name, input in
            guard let urls = links[sanitizedName(name)] else { throw PipelineError.generation("Missing links for \(name)") }
            let ability = try NativeAbility(name: name, canonicalName: name.normalizedForSearch,
                                            generationIntroduced: input.generation("generationIntroduced").rawValue,
                                            bulbapediaURL: urls.url("bulbapediaURL"), pokemonDBURL: urls.url("pokemonDBURL"))
            var descriptions: [Game: String] = [:]
            for (key, value) in input.sorted(by: { $0.key < $1.key }) where key != "generationIntroduced" {
                guard let game = Game(catalogDescriptionKey: key) else { throw PipelineError.generation("Unknown description dataset \(key)") }
                if game.isNational || game.hasAbilities { descriptions[game] = value }
            }
            descriptions[.national] = Game.selectableGames.lazy.compactMap { descriptions[$0] }.first
            return AbilityInput(ability: ability, descriptions: descriptions)
        }
    }

    private static func readNumbers(_ loader: Helper) throws -> [Int: [String: Int]] {
        let mappings: [(filename: String, column: String, kind: String)] = [
            ("Alola", "alola", "alola"),
            ("Alola", "melemele", "melemele"),
            ("Alola", "akala", "akala"),
            ("Alola", "ulaula", "ulaula"),
            ("Alola", "poni", "poni"),
            ("CentralKalos", "centralKalos", "centralKalos"),
            ("CoastalKalos", "coastalKalos", "coastalKalos"),
            ("CrownTundra", "crownTundra", "crownTundra"),
            ("Galar", "galar", "galar"),
            ("Hoenn", "hoenn", "hoenn"),
            ("IsleOfArmor", "isleOfArmor", "isleOfArmor"),
            ("Johto", "johto", "johto"),
            ("Kanto", "kanto", "kanto"),
            ("MountainKalos", "mountainKalos", "mountainKalos"),
            ("National", "national", "national"),
            ("NewHoenn", "newHoenn", "newHoenn"),
            ("NewJohto", "newJohto", "newJohto"),
            ("NewKanto", "kanto", "letsGoKanto"),
            ("NewUnova", "newUnova", "newUnova"),
            ("PearlSinnoh", "sinnoh", "sinnoh"),
            ("Sinnoh", "sinnoh", "newSinnoh"),
            ("UltraAlola", "alola", "ultraAlola"),
            ("UltraAlola", "melemele", "ultraMelemele"),
            ("UltraAlola", "akala", "ultraAkala"),
            ("UltraAlola", "ulaula", "ultraUlaula"),
            ("UltraAlola", "poni", "ultraPoni"),
            ("Unova", "unova", "unova"),
            ("Hisui", "hisui", "hisui"),
            ("Paldea", "paldea", "paldea"),
            ("Kitakami", "kitakami", "kitakami"),
            ("Blueberry", "blueberry", "blueberry"),
        ]
        var result: [Int: [String: Int]] = [:]
        for (file, mappings) in Dictionary(grouping: mappings, by: \.filename) {
            for row in loader.loadTSV(from: "Research/PokedexNumbers/\(file)-Table 1.tsv") {
                let species = try row.dexNumber("national")
                for mapping in mappings where row.optional(mapping.column) != nil {
                    result[species, default: [:]][mapping.kind] = try row.dexNumber(mapping.column)
                }
            }
        }
        return result
    }
}

private extension Dictionary where Key == String, Value == String {
    func required(_ key: String) throws -> String {
        guard let value = self[key] else { throw PipelineError.generation("Missing reviewed input column \(key)") }
        return value
    }

    func optional(_ key: String) -> String? { self[key].flatMap { $0.isEmpty ? nil : $0 } }

    func integer(_ key: String) throws -> Int {
        guard let value = try Int(required(key)) else { throw PipelineError.generation("Invalid integer in \(key)") }
        return value
    }

    func generation(_ key: String) throws -> Generation {
        let value = try integer(key)
        guard let generation = Generation(rawValue: value) else {
            throw PipelineError.generation("Unknown Pokémon generation \(value) in \(key)")
        }
        return generation
    }

    func pokemonTypes() throws -> (primary: PokemonType, secondary: PokemonType?) {
        func type(_ text: String) throws -> PokemonType {
            guard let value = PokemonType(rawValue: text) else {
                throw PipelineError.generation("Unknown Pokémon type \(text)")
            }
            return value
        }
        return try (type(required("primaryType")), optional("secondaryType").map(type))
    }

    func dexNumber(_ key: String) throws -> Int {
        guard let value = try Int(required(key).replacingOccurrences(of: "#", with: "")), value >= 0 else {
            throw PipelineError.generation("Invalid Pokédex number in \(key)")
        }
        return value
    }

    func decimal(_ text: String, column: String) throws -> Double {
        guard let value = Double(text), value.isFinite else { throw PipelineError.generation("Invalid number in \(column)") }
        return value
    }

    func url(_ key: String) throws -> String {
        guard let url = try Helper.sanitizedURL(from: required(key)) else { throw PipelineError.generation("Invalid URL in \(key)") }
        return url.absoluteString
    }
}

private extension LevelingRate {

    init?(dictValue: String) {
        switch dictValue {
        case "Erratic": self = .erratic
        case "Fast": self = .fast
        case "Fluctuating": self = .fluctuating
        case "Medium Fast": self = .mediumFast
        case "Medium Slow": self = .mediumSlow
        case "Slow": self = .slow
        case "Unknown": self = .unknown
        default:
            return nil
        }
    }

}

private extension EggGroup {

    init?(dictValue: String) {
        switch dictValue.lowercased() {
        case "amorphous": self = .amorphous
        case "bug": self = .bug
        case "ditto": self = .ditto
        case "dragon": self = .dragon
        case "fairy": self = .fairy
        case "field": self = .field
        case "flying": self = .flying
        case "grass": self = .grass
        case "human-like": self = .humanLike
        case "mineral": self = .mineral
        case "monster": self = .monster
        case "undiscovered": self = .undiscovered
        case "water 1": self = .water1
        case "water 2": self = .water2
        case "water 3": self = .water3
        default:
            return nil
        }
    }

}


private extension Game {
    init?(catalogDescriptionKey: String) {
        switch catalogDescriptionKey {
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
        case "O.Ruby": self = .omegaRuby
        case "Alpha Sapphire": self = .alphaSapphire
        case "A.Sapphire": self = .alphaSapphire
        case "Sun": self = .sun
        case "Moon": self = .moon
        case "Ultra Sun": self = .ultraSun
        case "Ultra Moon": self = .ultraMoon
        case "Let's Go, Pikachu!": self = .letsGoPikachu
        case "Let's Go, Eevee!": self = .letsGoEevee
        case "Sword": self = .sword
        case "Shield": self = .shield
        case "Brilliant Diamond": self = .brilliantDiamond
        case "B.Diamond": self = .brilliantDiamond
        case "Shining Pearl": self = .shiningPearl
        case "S.Pearl": self = .shiningPearl
        case "Legends: Arceus": self = .legendsArceus
        case "Scarlet": self = .scarlet
        case "Violet": self = .violet
        case "National": self = .national
        default:
            return nil
        }
    }

}
