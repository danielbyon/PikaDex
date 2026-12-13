import Foundation
import PokedexCore
import SQLiteData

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

/// Direct, reviewed inputs for locations, encounters and item details.
public struct CatalogCoexistenceInputs {
    public let locations: [NativeLocation]
    public let maps: [NativeLocationMap]
    public let encounters: [NativeLocationPokemon]
    public let items: [NativeCatalogItem]
    public let bagItemInfo: [NativeBagItemInfo]
    public let berryItemInfo: [NativeBerryItemInfo]

    public init(loader: Helper, reference: CatalogReferenceInputs) throws {
        var locationRows: [NativeLocation] = []
        var maps: [NativeLocationMap] = []
        var encounters: [NativeLocationPokemon] = []
        var nextLocationID = 1
        var nextMapID = 1
        var nextEncounterID = 1
        var locationIDs: [LocationIdentity: Int] = [:]
        var pokemonIDs: [Game: [String: Int]] = [:]
        for input in reference.pokemon where !input.forms.isEmpty {
            pokemonIDs[input.game, default: [:]][CatalogLearnsets.speciesKey(for: input.pokemon.name)] = input.pokemon.id
        }
        var locationLinks: [String: [String: String]] = [:]
        for row in loader.loadTSV(from: "Research/LocationExternalLinks.tsv") {
            guard let region = row["region"], let name = row["name"] else { continue }
            locationLinks["\(region)-\(name)"] = row
        }

        func location(_ candidate: String, sourceRegion: String, game: Game) throws -> Int {
            let name = Self.resolvedLocationName(candidate, game: game)
            let region = Self.resolvedRegionName(location: name, sourceRegion: sourceRegion)
            let key = LocationIdentity(game: game, region: region, name: name)
            if let existing = locationIDs[key] { return existing }
            guard let regionValue = Region(rawValue: region) else {
                throw PipelineError.generation("Unknown region \(region) for \(name)")
            }
            let links = locationLinks["\(sourceRegion)-\(name)"] ?? locationLinks["\(region)-\(name)"]
            let row = NativeLocation(
                id: nextLocationID, dataset: game.rawValue, region: regionValue.rawValue, name: name,
                canonicalName: name.normalizedForSearch, nameIndex: 0,
                bulbapediaURL: Self.locationBulbapediaURL(
                    name: name, game: game, externalURL: links?["bulbapediaURL"]
                ),
                pokemonDBURL: links?["pokemonDBURL"].flatMap(Helper.sanitizedURL(from:))?.absoluteString
            )
            nextLocationID += 1
            locationRows.append(row)
            locationIDs[key] = row.id
            return row.id
        }

        func addLocationEntries(_ input: Any, sourceName: String, sourceRegion: String) throws {
            guard let generations = input as? [String: [String: [String: [String: Any]]]] else {
                throw PipelineError.generation("Invalid encounter location input for \(sourceName)")
            }
            for (generationKey, areas) in generations.sorted(by: { $0.key < $1.key }) {
                guard let generation = Int(generationKey).flatMap(Generation.init(rawValue:)) else {
                    throw PipelineError.generation("Unknown location generation \(generationKey)")
                }
                for (areaName, methods) in areas.sorted(by: { $0.key < $1.key }) {
                    for (methodName, methodValue) in methods.sorted(by: { $0.key < $1.key }) {
                        guard let method = CaptureMethod(rawValue: methodName),
                              let methodInfo = methodValue as? [String: Any],
                              let conditions = methodInfo["pokemon"] as? [String: [[String: Any]]] else {
                            throw PipelineError.generation("Invalid encounter method \(methodName) at \(sourceName)")
                        }
                        for (conditionValue, rows) in conditions.sorted(by: { $0.key < $1.key }) {
                            let condition = conditionValue.removingQuotes()
                            for row in rows {
                                guard let speciesName = row["name"] as? String,
                                      let rawRarity = row["rarity"] as? String,
                                      let rawLevels = row["levels"] as? String,
                                      let abbreviations = row["games"] as? [String] else {
                                    throw PipelineError.generation("Incomplete encounter row at \(sourceName)")
                                }
                                let games = try abbreviations.map { try Self.locationGame($0, generation: generation) }
                                let detail = (row["description"] as? String)?.removingQuotes()
                                let times: String?
                                if let values = row["times_of_day"] as? [String] {
                                    let parsed = try values.map { value -> TimeOfDay in
                                        guard let time = TimeOfDay(rawValue: value) else {
                                            throw PipelineError.generation("Unknown encounter time \(value)")
                                        }
                                        return time
                                    }
                                    times = parsed.map(\.rawValue).joined(separator: ",")
                                } else {
                                    times = nil
                                }
                                let rate: (type: String, value: String)
                                if let percent = Int(rawRarity.trimmingCharacters(in: CharacterSet(charactersIn: "%"))) {
                                    rate = (EncounterRateType.percent.rawValue, String(percent))
                                } else if rawRarity.lowercased() == "unknown" {
                                    rate = (EncounterRateType.unknown.rawValue, "")
                                } else {
                                    let rarity = EncounterRateRarity(rawValue: rawRarity.lowercased()) ?? .common
                                    rate = (EncounterRateType.rarity.rawValue, rarity.rawValue)
                                }
                                let levels: (low: Int, high: Int?)
                                if rawLevels == "—" {
                                    levels = (0, nil)
                                } else {
                                    let components = rawLevels.components(separatedBy: "-")
                                    guard let low = Int(components[0]) else {
                                        throw PipelineError.generation("Invalid encounter levels \(rawLevels)")
                                    }
                                    let high = components.count == 2 ? Int(components[1]) : nil
                                    if components.count == 2, high == nil {
                                        throw PipelineError.generation("Invalid encounter levels \(rawLevels)")
                                    }
                                    levels = (low, high)
                                }
                                let speciesKey = CatalogLearnsets.speciesKey(for: speciesName)
                                for game in games {
                                    guard let pokemonID = pokemonIDs[game]?[speciesKey] else { continue }
                                    let locationID = try location(sourceName, sourceRegion: sourceRegion, game: game)
                                    encounters.append(NativeLocationPokemon(
                                        id: nextEncounterID, dataset: game.rawValue, locationID: locationID,
                                        pokemonID: pokemonID, detail: detail, area: areaName,
                                        captureMethod: method.rawValue, encounterCondition: condition,
                                        encounterRate: rate.value, encounterRateType: rate.type,
                                        levelLow: levels.low, levelHigh: levels.high, timeOfDay: times
                                    ))
                                    nextEncounterID += 1
                                }
                            }
                        }
                    }
                }
            }
        }

        let standard = try JSONSerialization.jsonObject(with: loader.loadJSONData(from: "Data/PokemonLocations.json"))
        guard let standardRegions = standard as? [String: [String: Any]] else {
            throw PipelineError.generation("Invalid PokemonLocations.json")
        }
        for (region, entries) in standardRegions.sorted(by: { $0.key < $1.key }) {
            for (name, value) in entries.sorted(by: { $0.key < $1.key }) {
                guard !(name == "Fortree City" && region == "hoenn") else { continue }
                try addLocationEntries(value, sourceName: name, sourceRegion: region)
            }
        }
        let manual = try JSONSerialization.jsonObject(with: loader.loadJSONData(from: "Research/ManualPokemonLocations.json"))
        guard let manualRegions = manual as? [String: [String: Any]] else {
            throw PipelineError.generation("Invalid ManualPokemonLocations.json")
        }
        for (region, entries) in manualRegions.sorted(by: { $0.key < $1.key }) {
            for (name, value) in entries.sorted(by: { $0.key < $1.key }) {
                try addLocationEntries(value, sourceName: name, sourceRegion: region)
            }
        }

        // National inherits each species' encounters from its newest game with forms.
        let nationalPokemonIDs = pokemonIDs[.national] ?? [:]
        let speciesGroups = Dictionary(grouping: reference.pokemon, by: { CatalogLearnsets.speciesKey(for: $0.pokemon.name) })
        for key in speciesGroups.keys.sorted() {
            guard let candidates = speciesGroups[key],
                  let source = Game.releasedGames.lazy.compactMap({ game in
                      candidates.first(where: { $0.game == game && !$0.forms.isEmpty })
                  }).first,
                  let nationalID = nationalPokemonIDs[key] else { continue }
            let sourceRows = encounters.filter { $0.pokemonID == source.pokemon.id }
            for row in sourceRows {
                guard let sourceLocation = locationRows.first(where: { $0.id == row.locationID }) else {
                    throw PipelineError.generation("Encounter references a missing location")
                }
                let nationalLocationID = try location(sourceLocation.name, sourceRegion: sourceLocation.region, game: .national)
                encounters.append(NativeLocationPokemon(
                    id: nextEncounterID, dataset: Game.national.rawValue, locationID: nationalLocationID,
                    pokemonID: nationalID, detail: row.detail, area: row.area, captureMethod: row.captureMethod,
                    encounterCondition: row.encounterCondition, encounterRate: row.encounterRate,
                    encounterRateType: row.encounterRateType, levelLow: row.levelLow, levelHigh: row.levelHigh,
                    timeOfDay: row.timeOfDay
                ))
                nextEncounterID += 1
            }
        }
        for game in [Game.brilliantDiamond, .shiningPearl, .national] {
            _ = try location("Grand Underground", sourceRegion: Region.sinnoh.rawValue, game: game)
        }

        let wildDens = try JSONSerialization.jsonObject(with: loader.loadJSONData(from: "Data/PokemonWildDen.json"))
        guard let denLocations = wildDens as? [String: [String: [String: [[String: Any]]]]] else {
            throw PipelineError.generation("Invalid PokemonWildDen.json")
        }
        let starKeys = ["one", "two", "three", "four", "five"]
        for (locationName, dens) in denLocations.sorted(by: { $0.key < $1.key }) {
            for (denName, pools) in dens.sorted(by: { $0.key < $1.key }) {
                for (poolName, entries) in pools.sorted(by: { $0.key < $1.key }) {
                    for pool in entries {
                        var games: [Game] = []
                        if pool["sword"] as? Bool == true { games.append(.sword) }
                        if pool["shield"] as? Bool == true { games.append(.shield) }
                        guard let speciesName = pool["pokemon"] as? String else {
                            throw PipelineError.generation("Wild den is missing its Pokémon name")
                        }
                        for game in games {
                            guard let pokemonID = pokemonIDs[game]?[CatalogLearnsets.speciesKey(for: speciesName)] else { continue }
                            let locationID = try location(locationName, sourceRegion: Region.galar.rawValue, game: game)
                            for (index, key) in starKeys.enumerated() {
                                guard let text = pool[key] as? String else {
                                    throw PipelineError.generation("Wild den is missing its \(key)-star rate")
                                }
                                guard text != "0%" else { continue }
                                guard let percent = Int(text.trimmingCharacters(in: CharacterSet(charactersIn: "%"))) else {
                                    throw PipelineError.generation("Invalid wild den rate \(text)")
                                }
                                // The legacy loader leaves levelHigh unset for dens, so Core Data stores its default of 0.
                                encounters.append(NativeLocationPokemon(
                                    id: nextEncounterID, dataset: game.rawValue, locationID: locationID,
                                    pokemonID: pokemonID, detail: nil, area: "Den \(denName)",
                                    captureMethod: CaptureMethod.wildDen.rawValue, encounterCondition: poolName.removingQuotes(),
                                    encounterRate: String(percent), encounterRateType: EncounterRateType.percent.rawValue,
                                    levelLow: -(index + 1), levelHigh: 0, timeOfDay: nil
                                ))
                                nextEncounterID += 1
                            }
                        }
                    }
                }
            }
        }

        for row in loader.loadTSV(from: "Research/LocationMaps.tsv") {
            let name = try row.required("location")
            let sourceRegion = try row.required("region")
            guard let game = Game(rawValue: try row.required("game")) else {
                throw PipelineError.generation("Unknown map dataset")
            }
            maps.append(NativeLocationMap(
                id: nextMapID, locationID: try location(name, sourceRegion: sourceRegion, game: game),
                dataset: game.rawValue, areaName: try row.required("areaName"), filename: try row.required("filename")
            ))
            nextMapID += 1
        }
        var locationIndices: [Int: Int] = [:]
        for rows in Dictionary(grouping: locationRows, by: \.dataset).values {
            for (index, row) in rows.sorted(by: Self.locationComesBefore).enumerated() {
                locationIndices[row.id] = index
            }
        }
        self.locations = locationRows.map { row in
            return NativeLocation(id: row.id, dataset: row.dataset, region: row.region, name: row.name,
                                  canonicalName: row.canonicalName, nameIndex: locationIndices[row.id, default: 0],
                                  bulbapediaURL: row.bulbapediaURL, pokemonDBURL: row.pokemonDBURL)
        }
        self.maps = maps
        self.encounters = encounters
        let itemInputs = try Self.readItems(loader)
        self.items = itemInputs.items
        self.bagItemInfo = itemInputs.bag
        self.berryItemInfo = itemInputs.berries
    }

    /// Inserts each table after its referenced datasets and species are present.
    public func insert(into db: Database) throws {
        for start in stride(from: 0, to: locations.count, by: 100) {
            try NativeLocation.insert { Array(locations[start..<min(start + 100, locations.count)]) }.execute(db)
        }
        for start in stride(from: 0, to: maps.count, by: 200) {
            try NativeLocationMap.insert { Array(maps[start..<min(start + 200, maps.count)]) }.execute(db)
        }
        for start in stride(from: 0, to: encounters.count, by: 100) {
            try NativeLocationPokemon.insert { Array(encounters[start..<min(start + 100, encounters.count)]) }.execute(db)
        }
        for start in stride(from: 0, to: items.count, by: 100) {
            try NativeCatalogItem.insert { Array(items[start..<min(start + 100, items.count)]) }.execute(db)
        }
        for start in stride(from: 0, to: bagItemInfo.count, by: 200) {
            try NativeBagItemInfo.insert { Array(bagItemInfo[start..<min(start + 200, bagItemInfo.count)]) }.execute(db)
        }
        for start in stride(from: 0, to: berryItemInfo.count, by: 200) {
            try NativeBerryItemInfo.insert { Array(berryItemInfo[start..<min(start + 200, berryItemInfo.count)]) }.execute(db)
        }
    }

    private static func readItems(_ loader: Helper) throws -> (items: [NativeCatalogItem], bag: [NativeBagItemInfo], berries: [NativeBerryItemInfo]) {
        let source = try JSONDecoder().decode([BulbapediaCatalogItem].self, from: loader.loadJSONData(from: "Data/BulbapediaItems.json"))
        let descriptions = try CatalogItemDescriptions(loader: loader)
        let bulbapediaLinks = loader.loadExternalLinksTSV(from: "Research/ItemExternalLinksBulbapedia.tsv")
        let pokemonDBLinks = loader.loadExternalLinksTSV(from: "Research/ItemExternalLinksPokemonDB.tsv")
        var itemsByKey: [String: [Game: CatalogItemRecord]] = [:]

        for input in source {
            let generation = try Self.generation(input.generationIntroduced)
            for game in Game.releasedGames {
                let key = sanitizedItemName(input.name)
                guard !input.name.lowercased().hasSuffix("berry"), itemsByKey[key]?[game] == nil,
                      let itemDescription = descriptions.description(for: input.name, game: game, bulbapedia: input.descriptions) else {
                    continue
                }
                let pocket = Self.itemPocket(input.pocket, game: game, itemGeneration: generation)
                let info = input.prices?[game.rawValue]
                guard let url = Helper.sanitizedURL(from: input.bulbapediaURL.absoluteString) else {
                    throw PipelineError.generation("Invalid Bulbapedia item URL for \(input.name)")
                }
                let pokemonDBURL = pokemonDBLinks[key]?["pokemonDBURL"].flatMap(Helper.sanitizedURL(from:))?.absoluteString
                itemsByKey[key, default: [:]][game] = CatalogItemRecord(
                    game: game, name: input.name, generationIntroduced: generation.rawValue,
                    imageName: input.imageName.removingDiacritics(), itemType: 0, itemDescription: itemDescription,
                    bulbapediaURL: url.absoluteString, pokemonDBURL: pokemonDBURL,
                    bag: NativeBagItemInfo(itemID: 0, itemDescription: itemDescription,
                                           cost: info?.parsedCost.map(Self.legacyPrice),
                                           sell: info?.parsedSell.map(Self.legacyPrice),
                                           pocket: pocket?.rawValue),
                    berry: nil
                )
            }
        }

        for row in loader.loadTSV(from: "Research/Berries.tsv") {
            guard let game = Game(rawValue: try row.required("game")) else {
                throw PipelineError.generation("Unknown berry dataset")
            }
            let name = try row.required("name")
            let key = sanitizedItemName(name)
            let text = try descriptions.pokemonDBDescription(for: name, game: game) ?? row.required("description").removingQuotes()
            guard let bulbapedia = bulbapediaLinks[key]?["bulbapediaURL"].flatMap(Helper.sanitizedURL(from:)) else {
                throw PipelineError.generation("Missing Bulbapedia berry link for \(name)")
            }
            let pokemonDBURL = pokemonDBLinks[key]?["pokemonDBURL"].flatMap(Helper.sanitizedURL(from:))?.absoluteString
        func taste(_ key: String) throws -> Int {
            guard let value = row.optional(key) else { return -1 }
            guard let result = Int(value) else { throw PipelineError.generation("Invalid berry taste \(key) for \(name)") }
                return result
            }
        let firmness = try Self.firmness(row.required("firmness"), itemName: name)
        // The legacy loader leaves berry size at the Core Data model's 0.0 default.
            let berry = NativeBerryItemInfo(
                itemID: 0, itemDescription: text, firmness: firmness,
                spicy: try taste("spicy"), dry: try taste("dry"), sweet: try taste("sweet"),
            bitter: try taste("bitter"), sour: try taste("sour"), sizeInCm: 0
            )
            itemsByKey[key, default: [:]][game] = CatalogItemRecord(
                game: game, name: name, generationIntroduced: try row.integer("generation"),
                imageName: name.lowercased().replacingOccurrences(of: " ", with: "-").removingDiacritics(),
                itemType: 1, itemDescription: text, bulbapediaURL: bulbapedia.absoluteString,
                pokemonDBURL: pokemonDBURL, bag: nil, berry: berry
            )
        }

        for key in itemsByKey.keys.sorted() {
            guard let rows = itemsByKey[key],
                  let source = Game.releasedGames.lazy.compactMap({ rows[$0] }).first else { continue }
            itemsByKey[key, default: [:]][.national] = source.copy(for: .national)
        }
        for key in itemsByKey.keys.sorted() where itemsByKey[key]?[.scarlet] == nil {
            guard let national = itemsByKey[key]?[.national] else { continue }
            itemsByKey[key, default: [:]][.scarlet] = national.copy(for: .scarlet)
            itemsByKey[key, default: [:]][.violet] = national.copy(for: .violet)
        }

        var items: [NativeCatalogItem] = []
        var bag: [NativeBagItemInfo] = []
        var berries: [NativeBerryItemInfo] = []
        var nextID = 1
        for (nameIndex, key) in itemsByKey.keys.sorted().enumerated() {
            for game in Game.allDatasets {
                guard let row = itemsByKey[key]?[game] else { continue }
                let item = NativeCatalogItem(
                    id: nextID, dataset: game.rawValue, nameIndex: nameIndex, name: row.name,
                    canonicalName: row.name.normalizedForSearch, generationIntroduced: row.generationIntroduced,
                    imageName: row.imageName, itemType: row.itemType, itemDescription: row.itemDescription,
                    bulbapediaURL: row.bulbapediaURL, pokemonDBURL: row.pokemonDBURL
                )
                items.append(item)
                if let detail = row.bag {
                    bag.append(NativeBagItemInfo(itemID: item.id, itemDescription: detail.itemDescription,
                                                 cost: detail.cost, sell: detail.sell, pocket: detail.pocket))
                }
                if let detail = row.berry {
                    berries.append(NativeBerryItemInfo(
                        itemID: item.id, itemDescription: detail.itemDescription, firmness: detail.firmness,
                        spicy: detail.spicy, dry: detail.dry, sweet: detail.sweet, bitter: detail.bitter,
                        sour: detail.sour, sizeInCm: detail.sizeInCm
                    ))
                }
                nextID += 1
            }
        }
        return (items, bag, berries)
    }

    static func generation(_ value: String) throws -> Generation {
        guard let rawValue = Int(value), let generation = Generation(rawValue: rawValue) else {
            throw PipelineError.generation("Unknown item generation \(value)")
        }
        return generation
    }

    static func firmness(_ value: String, itemName: String) throws -> String? {
        guard !value.isEmpty else { return nil }
        guard BerryFirmness(rawValue: value) != nil else {
            throw PipelineError.generation("Unknown berry firmness \(value) for \(itemName)")
        }
        return value
    }

    /// Uses the same pocket keys as the legacy loader's item data.
    static func itemPocket(_ pockets: [String: Pocket], game: Game, itemGeneration: Generation) -> Pocket? {
        guard itemGeneration != .i else { return .items }
        if let gamePocket = pockets[game.rawValue] { return gamePocket }
        guard let generation = game.metadata?.generation else { return nil }
        return pockets[generationDictionaryKey(generation)]
    }

    /// Names the generation-wide pocket entries used in the reviewed item JSON.
    private static func generationDictionaryKey(_ generation: Generation) -> String {
        switch generation {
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

    /// Matches the legacy model's optional 16-bit price columns.
    static func legacyPrice(_ value: Int) -> Int {
        Int(Int16(truncatingIfNeeded: value))
    }

    /// Orders equal location names by the legacy `Region` enum order.
    static func locationComesBefore(_ lhs: NativeLocation, _ rhs: NativeLocation) -> Bool {
        if lhs.name == rhs.name {
            return Region(rawValue: lhs.region)! < Region(rawValue: rhs.region)!
        }
        return lhs.name < rhs.name
    }

    /// Restores the URL assigned to Grand Underground rows by the legacy loader.
    static func locationBulbapediaURL(name: String, game: Game, externalURL: String?) -> String? {
        if name == "Grand Underground", [.brilliantDiamond, .shiningPearl, .national].contains(game) {
            return "https://bulbapedia.bulbagarden.net/wiki/Grand_Underground"
        }
        return externalURL.flatMap(Helper.sanitizedURL(from:))?.absoluteString
    }

    private static func locationGame(_ abbreviation: String, generation: Generation) throws -> Game {
        let game: Game?
        switch generation {
        case .i: game = ["R": .red, "B": .blue, "Y": .yellow][abbreviation]
        case .ii: game = ["G": .gold, "S": .silver, "C": .crystal][abbreviation]
        case .iii: game = ["R": .ruby, "S": .sapphire, "E": .emerald, "FR": .fireRed, "LG": .leafGreen][abbreviation]
        case .iv: game = ["D": .diamond, "P": .pearl, "Pt": .platinum, "HG": .heartGold, "SS": .soulSilver][abbreviation]
        case .v: game = ["B": .black, "W": .white, "B2": .black2, "W2": .white2][abbreviation]
        case .vi: game = ["X": .x, "Y": .y, "OR": .omegaRuby, "AS": .alphaSapphire][abbreviation]
        case .vii: game = ["S": .sun, "M": .moon, "US": .ultraSun, "UM": .ultraMoon, "LGP": .letsGoPikachu, "LGE": .letsGoEevee][abbreviation]
        case .viii: game = ["Sw": .sword, "Sh": .shield, "BD": .brilliantDiamond, "SP": .shiningPearl, "LA": .legendsArceus][abbreviation]
        case .ix: game = ["S": .scarlet, "V": .violet][abbreviation]
        case .all: game = .national
        }
        guard let game else { throw PipelineError.generation("Unknown \(generation) location game abbreviation \(abbreviation)") }
        return game
    }

    private static func resolvedLocationName(_ name: String, game: Game) -> String {
        guard name == "Team Magma/Aqua Hideout" else { return name }
        if game == .ruby || game == .emerald || game == .omegaRuby { return "Team Magma Hideout" }
        if game == .sapphire || game == .alphaSapphire { return "Team Aqua Hideout" }
        return name
    }

    private static func resolvedRegionName(location: String, sourceRegion: String) -> String {
        let sevii = Set([
            "One Island", "Two Island", "Three Island", "Four Island", "Five Island", "Six Island", "Seven Island",
            "Treasure Beach", "Kindle Road", "Cape Brink", "Bond Bridge", "Three Isle Port", "Three Isle Path",
            "Resort Gorgeous", "Water Labyrinth", "Five Isle Meadow", "Memorial Pillar", "Outcast Island",
            "Green Path", "Water Path", "Ruin Valley", "Trainer Tower", "Canyon Entrance", "Sevault Canyon",
            "Tanoby Ruins", "Mt. Ember", "Berry Forest", "Icefall Cave", "Rocket Warehouse", "Lost Cave",
            "Altering Cave", "Pattern Bush", "Dotted Hole", "Tanoby Key", "Tanoby Chambers", "Navel Rock", "Birth Island"
        ])
        if ["kanto", "hoenn"].contains(sourceRegion.lowercased()), sevii.contains(location) {
            return Region.seviiIslands.rawValue
        }
        return sourceRegion
    }
}

private struct LocationIdentity: Hashable {
    let game: Game
    let region: String
    let name: String
}

private struct BulbapediaCatalogItem: Decodable {
    struct Price: Decodable {
        let cost: String
        let sell: String
        var parsedCost: Int? { Int(cost) }
        var parsedSell: Int? { Int(sell) }
    }

    let bulbapediaURL: URL
    let descriptions: [String: String]
    let generationIntroduced: String
    let imageName: String
    let name: String
    let pocket: [String: Pocket]
    let prices: [String: Price]?
}

private struct CatalogItemRecord {
    let game: Game
    let name: String
    let generationIntroduced: Int
    let imageName: String
    let itemType: Int
    let itemDescription: String
    let bulbapediaURL: String
    let pokemonDBURL: String?
    let bag: NativeBagItemInfo?
    let berry: NativeBerryItemInfo?

    func copy(for game: Game) -> CatalogItemRecord {
        let copiedBag: NativeBagItemInfo?
        if let bag {
            copiedBag = NativeBagItemInfo(
                itemID: 0, itemDescription: bag.itemDescription,
                cost: bag.cost, sell: bag.sell, pocket: bag.pocket
            )
        } else {
            copiedBag = nil
        }
        let copiedBerry: NativeBerryItemInfo?
        if let berry {
            copiedBerry = NativeBerryItemInfo(
                itemID: 0, itemDescription: berry.itemDescription, firmness: berry.firmness,
                spicy: berry.spicy, dry: berry.dry, sweet: berry.sweet, bitter: berry.bitter,
                sour: berry.sour, sizeInCm: 0
            )
        } else {
            copiedBerry = nil
        }
        return CatalogItemRecord(game: game, name: name, generationIntroduced: generationIntroduced,
                          imageName: imageName, itemType: itemType, itemDescription: itemDescription,
                          bulbapediaURL: bulbapediaURL, pokemonDBURL: pokemonDBURL,
                          bag: copiedBag, berry: copiedBerry)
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
