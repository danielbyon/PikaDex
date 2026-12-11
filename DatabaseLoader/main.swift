//
//  main.swift
//  DatabaseLoader
//
//  Created by Daniel Byon on 1/2/20.
//  Copyright © 2020 Daniel Byon. All rights reserved.
//

import Foundation
import CoreData
import PokedexCore
import DatabasePipelineSupport

/// Keeps one generation run's Core Data container and lookup tables together.
/// The loader uses its view context synchronously on the main actor.
@MainActor
private final class LoaderState {
    let container: NSPersistentContainer
    let context: NSManagedObjectContext

    var allPokemon: [Int: [Game: StoredPokemon]] = [:]
    var allPokemonByName: [String: [Game: StoredPokemon]] = [:]
    var allAbilities: [String: StoredAbility] = [:]
    var allItems: [String: [Game: StoredItem]] = [:]
    var allLocations: [Game: [String: StoredLocation]] = [:]
    var locationCaptureMethods: Set<CaptureMethod> = []

    init(container: NSPersistentContainer) {
        self.container = container
        self.context = container.viewContext
    }

    func getPokemon(forName name: String, game: Game) -> StoredPokemon {
        allPokemonByName[CatalogLearnsets.speciesKey(for: name)]![game]!
    }

    func getAbility(forName name: String) -> StoredAbility {
        allAbilities[sanitizedName(name)]!
    }

    func getLocation(forName locationName: String, region: String, game: Game) -> StoredLocation? {
        allLocations[game]?[locationName + region]
    }

    func setLocation(_ location: StoredLocation, forName locationName: String, region: String, game: Game) {
        var gameLocations = allLocations[game] ?? [:]
        gameLocations[locationName + region] = location
        allLocations[game] = gameLocations
    }

}

let loaderOptions: DatabaseLoaderOptions
let loader: Helper
let referenceInputs: CatalogReferenceInputs
let moveInputs: CatalogMoveInputs
do {
    loaderOptions = try DatabaseLoaderOptions.parse(Array(CommandLine.arguments.dropFirst()))
    loader = Helper(options: loaderOptions)
    referenceInputs = try CatalogReferenceInputs(loader: loader)
    moveInputs = try CatalogMoveInputs(loader: loader)
} catch let error as PipelineError {
    FileHandle.standardError.write(Data("error: \(error.description)\n".utf8))
    exit(error.exitCode)
} catch {
    FileHandle.standardError.write(Data("error: \(error.localizedDescription)\n".utf8))
    exit(3)
}
private let loaderState = LoaderState(container: loader.loadContainer(removeExistingContainer: true))

// MARK: - Main
print("Pokedex Database Loader")
print()


// MARK: - Abilities
print("--- Abilities ---")
for (index, input) in referenceInputs.abilities.enumerated() {
    let row = input.ability
    let ability = StoredAbility(context: loaderState.context)
    loaderState.allAbilities[sanitizedName(row.name)] = ability
    ability.name = row.name
    ability.index = index
    ability.z_bulbapediaURL = row.bulbapediaURL
    ability.z_pokemonDBURL = row.pokemonDBURL
    ability.z_generationIntroduced = Int16(row.generationIntroduced)
    for (game, description) in input.descriptions {
        ability.setDescription(description, forGame: game)
    }
}

// MARK: - Moves and machines
var legacyMovesByID: [Int: StoredMove] = [:]
var legacyMachinesByID: [Int: StoredMachine] = [:]
do {
    for row in moveInputs.moves {
        guard let game = Game(rawValue: row.dataset) else {
            throw PipelineError.generation("Invalid dataset on move \(row.name): \(row.dataset)")
        }
        let move = StoredMove(context: loaderState.context)
        move.game = game
        move.name = row.name
        move.index = row.moveIndex
        move.z_type = row.type
        move.z_category = row.category
        move.z_generationIntroduced = Int16(row.generationIntroduced)
        move.accuracy = row.accuracy
        move.power = row.power
        move.pp = row.pp
        move.maxPP = row.maxPP
        move.priority = row.priority
        move.moveDescription = row.moveDescription
        move.targetDescription = row.targetDescription
        move.targetSelf = row.targetSelf
        move.targetAlly1 = row.targetAlly1
        move.targetAlly2 = row.targetAlly2
        move.targetEnemy1 = row.targetEnemy1
        move.targetEnemy2 = row.targetEnemy2
        move.targetEnemy3 = row.targetEnemy3
        move.z_bulbapediaURL = row.bulbapediaURL
        move.z_pokemonDBURL = row.pokemonDBURL
        legacyMovesByID[row.id] = move
    }

    for row in moveInputs.machines {
        guard let game = Game(rawValue: row.dataset), let type = MachineType(intValue: row.type),
              let move = legacyMovesByID[row.moveID], move.game == game else {
            throw PipelineError.generation("Invalid machine \(row.number) in \(row.dataset) with move ID \(row.moveID)")
        }
        let machine = StoredMachine(context: loaderState.context)
        machine.game = game
        machine.number = row.number
        machine.type = type
        machine.move = move
        legacyMachinesByID[row.id] = machine
    }
} catch {
    FileHandle.standardError.write(Data("error: \(error)\n".utf8))
    exit(3)
}

// MARK: - Pokemon
print("--- Pokemon ---")
let speciesNames = Set(referenceInputs.pokemon.map { sanitizedName($0.pokemon.name) }).sorted()
let nameIndices = Dictionary(uniqueKeysWithValues: speciesNames.enumerated().map { ($1, $0) })

@MainActor
func storedStats(_ row: NativeFormStats) -> StoredStats {
    let stats = StoredStats(context: loaderState.context)
    stats.hp = row.hp
    stats.attack = row.attack
    stats.defense = row.defense
    stats.specialAttack = row.specialAttack
    stats.specialDefense = row.specialDefense
    stats.speed = row.speed
    return stats
}

var legacyPokemonByID: [Int: StoredPokemon] = [:]
var legacyFormsByID: [Int: StoredPokemonForm] = [:]
for input in referenceInputs.pokemon {
    let row = input.pokemon
    let pokemon = StoredPokemon(context: loaderState.context)
    pokemon.name = row.name
    pokemon.index = row.speciesIndex
    pokemon.game = input.game
    pokemon.z_overallPrimaryType = row.overallPrimaryType
    pokemon.z_overallSecondaryType = row.overallSecondaryType
    pokemon.z_generationIntroduced = Int16(row.generationIntroduced)
    pokemon.catchRate = row.catchRate
    pokemon.z_levelingRate = row.levelingRate
    pokemon.maleRatio = row.maleRatio
    pokemon.z_eggGroups = row.eggGroups
    pokemon.z_bulbapediaURL = row.bulbapediaURL
    pokemon.z_pokemonDBURL = row.pokemonDBURL
    if !input.forms.isEmpty { pokemon.spriteName = row.spriteName }

    let numbers = StoredPokedexNumbers(context: loaderState.context)
    for (kind, number) in referenceInputs.numbersBySpecies[row.speciesIndex] ?? [:] {
        numbers.setValue(number, forKey: "z_" + kind)
    }
    pokemon.pokedexNumbers = numbers
    let key = sanitizedName(row.name)
    pokemon.forms = input.forms.map { source in
        let value = source.form
        let form = StoredPokemonForm(context: loaderState.context)
        form.name = value.name
        form.game = input.game
        form.index = row.speciesIndex
        form.pokemonIndex = row.speciesIndex
        form.i_pokemonNameIndex = Int16(nameIndices[key]!)
        form.formIndex = value.ordinal
        form.familyName = value.familyName
        form.species = value.species
        form.pokedexEntry = value.pokedexEntry
        form.z_primaryType = value.primaryType
        form.z_secondaryType = value.secondaryType
        form.z_color = value.color
        form.heightInMeters = value.heightInMeters
        form.weightInKilograms = value.weightInKilograms
        form.baseExperienceYield = value.baseExperienceYield
        form.baseFriendship = value.baseFriendship
        form.baseStats = storedStats(source.baseStats)
        form.evYield = storedStats(source.evYield)
        for slot in source.slots {
            let ability = loaderState.getAbility(forName: slot.abilityName)
            switch slot.role {
            case "primary": form.primaryAbility = ability
            case "secondary": form.secondaryAbility = ability
            case "hidden": form.hiddenAbility = ability
            default: preconditionFailure("Unknown form ability role: \(slot.role)")
            }
        }
        legacyFormsByID[value.id] = form
        return form
    }
    legacyPokemonByID[row.id] = pokemon
    loaderState.allPokemon[row.speciesIndex, default: [:]][input.game] = pokemon
    loaderState.allPokemonByName[key, default: [:]][input.game] = pokemon
}

func latestPokemon(_ pokemons: [Game: StoredPokemon]) -> StoredPokemon {
    for game in Game.allGamesNewestFirstExceptNational {
        if let matchingPokemon = pokemons[game],
           !matchingPokemon.forms.isEmpty {
            return matchingPokemon
        }
    }

    fatalError("Should never get here")
}

// MARK: - Learnsets
print("--- Pokemon Moves ---")
do {
    try CatalogLearnsets.generate(loader: loader, reference: referenceInputs, moves: moveInputs) { row, fatherIDs in
        guard let form = legacyFormsByID[row.formID], let move = legacyMovesByID[row.moveID],
              let game = Game(rawValue: row.dataset), let method = LearnsetType(rawValue: row.method) else {
            throw PipelineError.generation("Unresolved form, move, game or method on learnset entry \(row.id)")
        }
        let entry = StoredLearnsetEntry(context: loaderState.context)
        entry.game = game
        entry.learnsetType = method
        entry.level = row.level
        entry.form = form
        entry.move = move
        if let id = row.machineID {
            guard let machine = legacyMachinesByID[id] else {
                throw PipelineError.generation("Missing machine \(id) on learnset entry \(row.id)")
            }
            entry.machine = machine
        }
        if !fatherIDs.isEmpty {
            entry.fathers = try fatherIDs.map { id in
                guard let pokemon = legacyPokemonByID[id] else {
                    throw PipelineError.generation("Missing father \(id) on learnset entry \(row.id)")
                }
                return pokemon
            }
        }
    }
} catch {
    FileHandle.standardError.write(Data("error: \(error)\n".utf8))
    exit(3)
}

// MARK: - Locations
print("--- Locations ---")
let locationPercentFormatter: NumberFormatter = {
    let formatter = NumberFormatter()
    formatter.numberStyle = .percent
    return formatter
}()
func resolveLocationName(forLocationName locationName: String, game: Game) -> String {
    if ["Team Magma/Aqua Hideout"].contains(locationName) {
        if game == .ruby || game == .emerald || game == .omegaRuby {
            return "Team Magma Hideout"
        } else if game == .sapphire || game == .emerald || game == .alphaSapphire {
            return "Team Aqua Hideout"
        } else {
            return locationName
        }
    } else {
        return locationName
    }
}
func resolveRegionName(forLocationName locationName: String, regionName: String) -> String {
    if ["kanto", "hoenn"].contains(regionName.lowercased()),
       [
        "One Island",
        "Two Island",
        "Three Island",
        "Four Island",
        "Five Island",
        "Six Island",
        "Seven Island",
        "Treasure Beach",
        "Kindle Road",
        "Cape Brink",
        "Bond Bridge",
        "Three Isle Port",
        "Three Isle Path",
        "Resort Gorgeous",
        "Water Labyrinth",
        "Five Isle Meadow",
        "Memorial Pillar",
        "Outcast Island",
        "Green Path",
        "Water Path",
        "Ruin Valley",
        "Trainer Tower",
        "Canyon Entrance",
        "Sevault Canyon",
        "Tanoby Ruins",
        "Mt. Ember",
        "Berry Forest",
        "Icefall Cave",
        "Rocket Warehouse",
        "Lost Cave",
        "Altering Cave",
        "Pattern Bush",
        "Dotted Hole",
        "Tanoby Key",
        "Tanoby Chambers",
        "Navel Rock",
        "Birth Island"
       ].contains(locationName) {
        return Region.seviiIslands.rawValue
    } else {
        return regionName
    }
}
let locationExternalLinksDict: [String: [String: String]] = {
    let file = loader.loadTSV(from: "Research/LocationExternalLinks.tsv")
    var retVal: [String: [String: String]] = [:]
    for dict in file {
        let region = dict["region"]!
        let name = dict["name"]!
        let key = "\(region)-\(name)"
        retVal[key] = dict
    }
    return retVal
}()
@MainActor
func getOrMakeLocation(withName locationNameCandidate: String, regionName: String, game: Game) -> StoredLocation {
    let location: StoredLocation
    let locationName = resolveLocationName(forLocationName: locationNameCandidate, game: game)
    let resolvedRegionName = resolveRegionName(forLocationName: locationName, regionName: regionName)
    if let existingLocation = loaderState.getLocation(forName: locationName, region: resolvedRegionName, game: game) {
        location = existingLocation
    } else {
        location = StoredLocation(context: loaderState.context)
        location.name = locationName
        location.region = Region(rawValue: resolvedRegionName)!
        location.game = game

        if let externalLinksDict = locationExternalLinksDict["\(regionName)-\(locationName)"] ?? locationExternalLinksDict["\(resolvedRegionName)-\(locationName)"] {
            location.bulbapediaURL = Helper.sanitizedURL(from: externalLinksDict["bulbapediaURL"]!)
            location.pokemonDBURL = Helper.sanitizedURL(from: externalLinksDict["pokemonDBURL"]!)
        }

        loaderState.setLocation(location, forName: locationName, region: resolvedRegionName, game: game)
    }
    return location
}
@MainActor
func processLocationDict(locationName: String, regionName: String, locationDict: [String: [String: [String: Any]]]) {
    for (generationNumber, areaDicts) in locationDict.sorted(by: { $0.key < $1.key }) {
        for (areaName, areaDict) in areaDicts.sorted(by: { $0.key < $1.key }) {
            for (methodName, methodAny) in areaDict.sorted(by: { $0.key < $1.key }) {
                let methodDict = methodAny as! [String: Any]
                let encounterMethodDicts = methodDict["pokemon"] as! [String: [[String: Any]]]
                for (encounterCondition, pokemonDicts) in encounterMethodDicts.sorted(by: { $0.key < $1.key }) {
                    for pokemonDict in pokemonDicts {
                        let games = (pokemonDict["games"] as! [String]).map { Game(locationAbbreviation: $0, generation: Generation(rawValue: Int(generationNumber)!)!) }
                        for game in games {
                            let location = getOrMakeLocation(withName: locationName, regionName: regionName, game: game)

                            let name = pokemonDict["name"] as! String
                            let pokemon = loaderState.getPokemon(forName: name, game: game)

                            let rarity = pokemonDict["rarity"] as! String
                            let encounterRate: EncounterRate
                            if let rarityInt = Int(rarity.trimmingCharacters(in: CharacterSet(charactersIn: "%"))) {
                                encounterRate = EncounterRate(rateType: .percent, rate: "\(rarityInt)")
                            } else if rarity.lowercased() == "unknown" {
                                encounterRate = .unknown
                            } else {
                                encounterRate = EncounterRate(rateType: .rarity, rate: rarity)
                            }

                            let levels = pokemonDict["levels"] as! String
                            let levelLow: Int
                            let levelHigh: Int?
                            if levels != "—" {
                                let levelComponents = levels.components(separatedBy: "-")
                                levelLow = Int(levelComponents[0])!
                                if levelComponents.count == 2 {
                                    levelHigh = Int(levelComponents[1])!
                                } else {
                                    levelHigh = nil
                                }
                            } else {
                                levelLow = 0
                                levelHigh = nil
                            }

                            let detail = (pokemonDict["description"] as? String)?.removingQuotes()

                            let timeOfDay = (pokemonDict["times_of_day"] as? [String])?.map { TimeOfDay(rawValue: $0)! }

                            let locationPokemon = StoredLocationPokemon(context: loaderState.context)
                            locationPokemon.pokemon = pokemon
                            locationPokemon.detail = detail
                            locationPokemon.area = areaName
                            locationPokemon.captureMethod = CaptureMethod(rawValue: methodName)!
                            locationPokemon.levelLow = levelLow
                            locationPokemon.levelHigh = levelHigh
                            locationPokemon.timeOfDay = timeOfDay
                            locationPokemon.encounterCondition = encounterCondition.removingQuotes()
                            locationPokemon.encounterRate = encounterRate
                            locationPokemon.game = game
                            locationPokemon.location = location

                            loaderState.locationCaptureMethods.insert(locationPokemon.captureMethod)
                        }
                    }
                }
            }
        }
    }
}
for (regionName, regionDict) in (loader.loadJSON(from: "Data/PokemonLocations.json") as! [String: [String: [String: [String: [String: Any]]]]])
    .sorted(by: { $0.key < $1.key }) {
    for (locationName, locationDict) in regionDict.sorted(by: { $0.key < $1.key }) {
        guard !(locationName == "Fortree City" && regionName == "hoenn") else { continue }
        processLocationDict(locationName: locationName, regionName: regionName, locationDict: locationDict)
    }
}
for (regionName, regionDict) in (loader.loadJSON(from: "Research/ManualPokemonLocations.json") as! [String: [String: [String: [String: [String: Any]]]]])
    .sorted(by: { $0.key < $1.key }) {
    for (locationName, locationDict) in regionDict.sorted(by: { $0.key < $1.key }) {
        processLocationDict(locationName: locationName, regionName: regionName, locationDict: locationDict)
    }
}

@MainActor
func makeLocationPokemonCopy(source: StoredLocationPokemon, pokemon: StoredPokemon, game: Game) {
    let destination = StoredLocationPokemon(context: loaderState.context)
    destination.pokemon = pokemon
    destination.detail = source.detail
    destination.area = source.area
    destination.captureMethod = source.captureMethod
    destination.levelLow = source.levelLow
    destination.levelHigh = source.levelHigh
    destination.timeOfDay = source.timeOfDay
    destination.encounterCondition = source.encounterCondition
    destination.encounterRate = source.encounterRate
    destination.game = game
    destination.location = getOrMakeLocation(withName: source.location.name, regionName: source.location.region.rawValue, game: game)
}

// Copy locations to national
for (_, gameToPokemon) in loaderState.allPokemonByName.sorted(by: { $0.key < $1.key }) {
    let latest = latestPokemon(gameToPokemon)
    let national = gameToPokemon[.national]!
    let locationPokemons = latest.z_locationPokemons!.allObjects as! [StoredLocationPokemon]

    for source in locationPokemons {
        makeLocationPokemonCopy(source: source, pokemon: national, game: .national)
    }
}

@MainActor
func makeGrandUndergroundLocation(for game: Game) {
    let location: StoredLocation
    location = StoredLocation(context: loaderState.context)
    location.name = "Grand Underground"
    location.region = .sinnoh
    location.game = game
    location.bulbapediaURL = URL(string: "https://bulbapedia.bulbagarden.net/wiki/Grand_Underground")!
    location.pokemonDBURL = nil

    loaderState.setLocation(location, forName: location.name, region: Region.sinnoh.rawValue, game: game)
}
makeGrandUndergroundLocation(for: .brilliantDiamond)
makeGrandUndergroundLocation(for: .shiningPearl)
makeGrandUndergroundLocation(for: .national)


// MARK: Galar Wild Dens
let wildDenStarKeys = ["one", "two", "three", "four", "five"]
for (locationName, locationDict) in (loader.loadJSON(from: "Data/PokemonWildDen.json") as! [String: [String: [String: [[String: Any]]]]])
    .sorted(by: { $0.key < $1.key }) {
    for (denName, denDict) in locationDict.sorted(by: { $0.key < $1.key }) {
        for (poolName, poolDicts) in denDict.sorted(by: { $0.key < $1.key }) {
            let area = "Den \(denName)"

            for poolDict in poolDicts {
                var games: [Game] = []
                if poolDict["sword"] as? Bool == true {
                    games.append(.sword)
                }
                if poolDict["shield"] as? Bool == true {
                    games.append(.shield)
                }

                games.forEach { game in
                    let location = loaderState.getLocation(forName: locationName, region: "galar", game: game)!
                    for (star, key) in wildDenStarKeys.enumerated() {
                        let percentString = poolDict[key] as! String
                        guard percentString != "0%" else { continue }

                        let level = -(star + 1)
                        let percent = Int(percentString.trimmingCharacters(in: CharacterSet(charactersIn: "%")))! // negative for stars

                        let locationPokemon = StoredLocationPokemon(context: loaderState.context)
                        locationPokemon.pokemon = loaderState.getPokemon(forName: poolDict["pokemon"] as! String, game: game)
                        locationPokemon.location = location
                        locationPokemon.game = game
                        locationPokemon.area = area
                        locationPokemon.levelLow = level
                        locationPokemon.encounterCondition = poolName.removingQuotes()
                        locationPokemon.encounterRate = .percent(percent)
                        locationPokemon.captureMethod = .wildDen

                        loaderState.locationCaptureMethods.insert(.wildDen)
                    }
                }
            }
        }
    }
}

// MARK: Location Maps
for mapDict in loader.loadTSV(from: "Research/LocationMaps.tsv") {
    let locationName = mapDict["location"]!
    let region = mapDict["region"]!
    let game = Game(rawValue: mapDict["game"]!)!
    let location = getOrMakeLocation(withName: locationName, regionName: region, game: game)

    let areaName = mapDict["areaName"]!
    let filename = mapDict["filename"]!

    let locationMap = StoredLocationMap(context: loaderState.context)
    locationMap.location = location
    locationMap.areaName = areaName
    locationMap.filename = filename
}


loaderState.allLocations.sorted(by: { $0.key.databaseIndex < $1.key.databaseIndex }).forEach {
    $0.value.values
        .sorted {
            if $0.name == $1.name {
                return $0.region < $1.region
            } else {
                return $0.name < $1.name
            }
        }
        .enumerated()
        .forEach { i, location in
            location.i_nameIndex = Int16(i)
        }
}

// MARK: - Items
print("--- Items ---")
let bulbapediaItems = try! JSONDecoder().decode([BulbapediaItem].self, from: loader.loadJSONData(from: "Data/BulbapediaItems.json"))
let itemDescriptions = try CatalogItemDescriptions(loader: loader)
let itemExternalLinksBulbapedia = loader.loadExternalLinksTSV(from: "Research/ItemExternalLinksBulbapedia.tsv")
let itemExternalLinksPokemonDB = loader.loadExternalLinksTSV(from: "Research/ItemExternalLinksPokemonDB.tsv")

for bulbapediaItem in bulbapediaItems {
    print("Processing item \(bulbapediaItem.name)")

    for game in Game.allGamesNewestFirstExceptNational {
        let generationIntroduced = Generation(rawValue: Int(bulbapediaItem.generationIntroduced)!)!

        let bulbapediaItemInfo = bulbapediaItem.itemInfo(for: game)
        let key = sanitizedItemName(bulbapediaItem.name)

        guard !bulbapediaItem.name.lowercased().hasSuffix("berry"),
              loaderState.allItems[key]?[game] == nil,
              let itemDescription = itemDescriptions.description(for: bulbapediaItem.name, game: game,
                                                                 bulbapedia: bulbapediaItem.descriptions,
                                                                 reportMissing: { print($0) }) else {
            continue
        }

        let item = StoredItem(context: loaderState.context)
        item.name = bulbapediaItem.name
        item.game = game
        item.i_gameIndex = Int16(game.index)
        item.generationIntroduced = generationIntroduced
        item.imageName = bulbapediaItem.imageName.removingDiacritics()
        item.itemType = .item
        item.itemDescription = itemDescription
        item.bulbapediaURL = bulbapediaItem.bulbapediaURL
        if let pokemonDBURLString = itemExternalLinksPokemonDB[sanitizedItemName(item.name)]?["pokemonDBURL"] {
            item.pokemonDBURL = URL(string: pokemonDBURLString)
        }

        let info = StoredBagItemInfo(context: loaderState.context)
        info.itemDescription = itemDescription
        info.cost = bulbapediaItemInfo.price?.cost?.toNSNumber()
        info.sell = bulbapediaItemInfo.price?.sell?.toNSNumber()

        if generationIntroduced == .i {
            info.pocket = .items
        } else {
            info.pocket = bulbapediaItemInfo.pocket
        }

        item.bagInfo = info

        if var items = loaderState.allItems[key] {
            items[game] = item
            loaderState.allItems[key] = items
        } else {
            loaderState.allItems[key] = [game: item]
        }
    }
}

for dict in loader.loadTSV(from: "Research/Berries.tsv") {
    let game = Game(rawValue: dict["game"]!)!
    let item = StoredItem(context: loaderState.context)
    item.name = dict["name"]!
    item.game = game
    item.i_gameIndex = Int16(item.game.index)
    item.generationIntroduced = Generation(rawValue: Int(dict["generation"]!)!)!
    item.imageName = item.name.lowercased().replacingOccurrences(of: " ", with: "-").removingDiacritics()
    item.itemType = .berry
    item.itemDescription = itemDescriptions.pokemonDBDescription(for: item.name, game: game, reportMissing: { print($0) }) ?? dict["description"]!.removingQuotes()
    item.bulbapediaURL = URL(string: itemExternalLinksBulbapedia[sanitizedItemName(item.name)]!["bulbapediaURL"]!)!
    if let pokemonDBURLString = itemExternalLinksPokemonDB[sanitizedItemName(item.name)]?["pokemonDBURL"] {
        item.pokemonDBURL = URL(string: pokemonDBURLString)
    }

    let info = StoredBerryItemInfo(context: loaderState.context)
    info.itemDescription = itemDescriptions.pokemonDBDescription(for: item.name, game: game, reportMissing: { print($0) }) ?? dict["description"]!.removingQuotes()
    info.firmness = dict["firmness"] != "" ? BerryFirmness(rawValue: dict["firmness"]!)! : nil
    info.spicy = dict["spicy"] != "" ? Int16(dict["spicy"]!)! : -1
    info.dry = dict["dry"] != "" ? Int16(dict["dry"]!)! : -1
    info.sweet = dict["sweet"] != "" ? Int16(dict["sweet"]!)! : -1
    info.bitter = dict["bitter"] != "" ? Int16(dict["bitter"]!)! : -1
    info.sour = dict["sour"] != "" ? Int16(dict["sour"]!)! : -1

    item.berryInfo = info

    let key = sanitizedItemName(item.name)
    if var items = loaderState.allItems[key] {
        items[game] = item
        loaderState.allItems[key] = items
    } else {
        loaderState.allItems[key] = [game: item]
    }
}

func latestItem(_ items: [Game: StoredItem]) -> StoredItem? {
    var gameCandidates = Game.allGamesNewestFirstExceptNational
    gameCandidates.removeAll { $0 == .national }
    for game in gameCandidates {
        if let matchingItem = items[game] {
            return matchingItem
        }
    }
    return nil
}

@MainActor
func makeItemCopy(source: StoredItem) -> StoredItem {
    let copy = StoredItem(context: loaderState.context)
    copy.name = source.name
    copy.generationIntroduced = source.generationIntroduced
    copy.imageName = source.imageName
    copy.itemType = source.itemType
    copy.itemDescription = source.itemDescription
    copy.bulbapediaURL = source.bulbapediaURL
    copy.pokemonDBURL = source.pokemonDBURL

    if let info = source.bagInfo {
        let destinationInfo = StoredBagItemInfo(context: loaderState.context)
        destinationInfo.itemDescription = info.itemDescription
        destinationInfo.cost = info.cost
        destinationInfo.sell = info.sell
        destinationInfo.pocket = info.pocket
        copy.bagInfo = destinationInfo
    }

    if let info = source.berryInfo {
        let destinationInfo = StoredBerryItemInfo(context: loaderState.context)
        destinationInfo.itemDescription = info.itemDescription
        destinationInfo.firmness = info.firmness
        destinationInfo.spicy = info.spicy
        destinationInfo.dry = info.dry
        destinationInfo.sweet = info.sweet
        destinationInfo.bitter = info.bitter
        destinationInfo.sour = info.sour
        copy.berryInfo = destinationInfo
    }
    return copy
}

// Copy items to national, using latest data
for (_, gameToItem) in loaderState.allItems.sorted(by: { $0.key < $1.key }) {
    guard let source = latestItem(gameToItem) else { continue }

    let copy = makeItemCopy(source: source)
    copy.game = .national
    copy.i_gameIndex = Game.national.index.toInt16()

    let key = sanitizedItemName(copy.name)
    if var items = loaderState.allItems[key] {
        items[.national] = copy
        loaderState.allItems[key] = items
    } else {
        loaderState.allItems[key] = [.national: copy]
    }
}

// Copy items to scarlet/violet, using national
for (_, gameToItem) in loaderState.allItems.sorted(by: { $0.key < $1.key }) where gameToItem[.scarlet] == nil {
    guard let source = gameToItem[.national] else { continue }

    let scarletCopy = makeItemCopy(source: source)
    scarletCopy.game = .scarlet
    scarletCopy.i_gameIndex = Game.scarlet.index.toInt16()

    let violetCopy = makeItemCopy(source: source)
    violetCopy.game = .violet
    violetCopy.i_gameIndex = Game.violet.index.toInt16()

    let key = sanitizedItemName(source.name)
    if var items = loaderState.allItems[key] {
        items[.scarlet] = scarletCopy
        items[.violet] = violetCopy
        loaderState.allItems[key] = items
    } else {
        loaderState.allItems[key] = [
            .scarlet: scarletCopy,
            .violet: violetCopy
        ]
    }
}

loaderState.allItems.keys
    .sorted()
    .enumerated()
    .forEach { i, key in
        let index = Int16(i)
        loaderState.allItems[key]!.sorted(by: { $0.key.databaseIndex < $1.key.databaseIndex })
            .forEach { $0.value.i_nameIndex = index }
    }


// MARK: - Evolutions
print("--- Evolutions ---")
do {
    let inputs = try CatalogEvolutionInputs(loader: loader, reference: referenceInputs, moves: moveInputs.moves)
    var storedByID: [Int: StoredEvolution] = [:]
    for row in inputs.evolutions {
        guard let from = legacyFormsByID[row.fromFormID], let to = legacyFormsByID[row.toFormID] else {
            throw PipelineError.generation("Missing legacy form for evolution \(row.id)")
        }
        let evolution = StoredEvolution(context: loaderState.context)
        evolution.z_game = row.dataset
        evolution.familyName = row.familyName
        evolution.from = from
        evolution.to = to
        evolution.z_methodName = row.methodName
        evolution.z_methodData = row.methodData
        evolution.z_conditionName = row.conditionName
        evolution.z_conditionData = row.conditionData
        evolution.z_conditionName2 = row.conditionName2
        evolution.z_conditionData2 = row.conditionData2
        if let id = row.moveID {
            guard let move = legacyMovesByID[id], move.game.rawValue == row.dataset else {
                throw PipelineError.generation("Missing legacy move \(id) for evolution \(row.id)")
            }
            evolution.move = move
        }
        if let id = row.pokemonID {
            guard let pokemon = legacyPokemonByID[id], pokemon.game.rawValue == row.dataset else {
                throw PipelineError.generation("Missing legacy Pokémon \(id) for evolution \(row.id)")
            }
            evolution.pokemon = pokemon
        }
        if let name = row.abilityName {
            guard let ability = loaderState.allAbilities[sanitizedName(name)], ability.name == name else {
                throw PipelineError.generation("Missing legacy ability \(name) for evolution \(row.id)")
            }
            evolution.ability = ability
        }
        if let name = row.itemName {
            guard let game = row.itemDataset.flatMap(Game.init(rawValue:)),
                  let item = loaderState.allItems[sanitizedItemName(name)]?[game], item.name == name, item.game == game else {
                throw PipelineError.generation("Missing legacy item \(name) for evolution \(row.id) in \(row.dataset)")
            }
            evolution.item = item
        }
        storedByID[row.id] = evolution
    }
    for (id, entries) in Dictionary(grouping: inputs.memberships, by: \.formID) {
        guard let form = legacyFormsByID[id] else {
            throw PipelineError.generation("Missing legacy form \(id) for family membership")
        }
        form.evolutions = try entries.map { entry in
            guard let evolution = storedByID[entry.evolutionID] else {
                throw PipelineError.generation("Missing legacy evolution \(entry.evolutionID) for form \(id)")
            }
            return evolution
        }
    }
} catch {
    FileHandle.standardError.write(Data("error: \(error)\n".utf8))
    exit(3)
}


// MARK: - Cleanup
print("--- Cleanup ---")

// Cleanup Pokemon that don't have forms
loaderState.allPokemon.values
    .flatMap { $0.values }
    .filter { $0.forms.isEmpty }
    .forEach { loaderState.context.delete($0) }

print()
print("Done importing!")
do {
    try loaderState.context.save()
    try Helper.close(loaderState.container)
    print("Saved isolated candidate database")
} catch {
    FileHandle.standardError.write(Data("error: Failed to save isolated candidate database: \(error.localizedDescription)\n".utf8))
    exit(3)
}

print("Finished importing")
