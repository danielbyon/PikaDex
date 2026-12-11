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
    var allMoves: [String: [Game: StoredMove]] = [:]
    var allTMs: [Game: [Int: StoredMachine]] = [:]
    var allHMs: [Game: [Int: StoredMachine]] = [:]
    var allTRs: [Game: [Int: StoredMachine]] = [:]
    var allLocations: [Game: [String: StoredLocation]] = [:]
    var levelLearnsetEntries: [String: StoredLearnsetEntry] = [:]
    var breedingLearnsetEntries: [StoredLearnsetEntry] = []
    var locationCaptureMethods: Set<CaptureMethod> = []
    var allEvolutions: [String: [Game: [StoredEvolution]]] = [:]

    init(container: NSPersistentContainer) {
        self.container = container
        self.context = container.viewContext
    }

    func getPokemon(forName name: String, game: Game) -> StoredPokemon {
        var name = name
        if name == "Boltound" {
            name = "Boltund"
        } else if name == "Shifty" {
            name = "Shiftry"
        } else if name == "Grimmsanrl" {
            name = "Grimmsnarl"
        } else if name == "Lycnaroc" {
            name = "Lycanroc"
        } else if name == "Pinchurchin" {
            name = "Pincurchin"
        } else if name == "NidoranM" {
            name = "Nidoran\u{2642}"
        } else if name == "Mamectric" {
            name = "Manectric"
        } else if name == "Doduro" {
            name = "Doduo"
        }
        return allPokemonByName[sanitizedName(name)]![game]!
    }

    func getItem(forName name: String, game: Game) -> StoredItem? {
        allItems[sanitizedItemName(name)]![game]
    }

    func getMove(forName name: String, game: Game) -> StoredMove? {
        allMoves[sanitizedMoveName(name)]![game]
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

    func getMachine(for machine: StoredMachine, game: Game) -> StoredMachine? {
        switch machine.type {
        case .tm:
            return allTMs[game]?[machine.number]
        case .hm:
            return allHMs[game]?[machine.number]
        case .tr:
            return allTRs[game]?[machine.number]
        }
    }
}

let loaderOptions: DatabaseLoaderOptions
let loader: Helper
let referenceInputs: CatalogReferenceInputs
do {
    loaderOptions = try DatabaseLoaderOptions.parse(Array(CommandLine.arguments.dropFirst()))
    loader = Helper(options: loaderOptions)
    referenceInputs = try CatalogReferenceInputs(loader: loader)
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

// MARK: - Moves
print("--- Moves ---")

func latestMove(name: String, moves: [Game: StoredMove]) -> StoredMove? {
    for generation in Generation.allCasesLatestFirst {
        for game in generation.games {
            if let move = moves[game] {
                return move
            }
        }
    }
    return nil
}

let moveDescriptionsDict = loader.loadJSON(from: "Data/MoveDescriptions.json") as! [String: [String: String]]
let moveExternalLinkDict = loader.loadExternalLinksTSV(from: "Research/MoveExternalLinks.tsv")
for (moveName, dict) in (loader.loadJSON(from: "Data/Moves.json") as! [String: [String: String]])
    .sorted(by: { $0.key < $1.key }) {
    let generationIntroduced = Generation(dictValue: dict["generationIntroduced"]!)!

    let key = sanitizedMoveName(moveName)
    var moves: [Game: StoredMove] = [:]
    Generation.allCases
        .filter { $0 >= generationIntroduced && $0 != .all }
        .map { $0.games }
        .flatMap { $0 }
        .forEach { game in
            let moveDescription: String
            if game.metadata?.generation == .i {
                // Moves did not have descriptions in Gen 1
                moveDescription = "This move has no description in \(game.title)."
            } else if let description = dict[game.rawValue] {//}?? moveDescriptionsDict[key]?[Game.pokemonDBKey(for: game)] {
                moveDescription = description
            } else {
                if let description = moves.keys.sorted().reversed().lazy.compactMap({ moves[$0]?.moveDescription }).first {
                    debugPrint("No description found for move \(moveName) in game \(game), using latest description")
                    moveDescription = description
                } else {
//                    debugPrint("No description found for move \(moveName) in game \(game), using default description")
//                    moveDescription = "This move has no description."
                    // TODO: Re-evaluate during testing, see if there's missing moves
                    // in real data
                    debugPrint("No description found for move \(moveName) in game \(game), skipping")
                    return
                }
            }

            let move = StoredMove(context: loaderState.context)
            move.name = moveName
            move.index = Int(dict["number"]!)!
            move.type = PokemonType(rawValue: dict["type"]!)!
            move.generationIntroduced = generationIntroduced
            move.game = game
            move.accuracy = Int(dict["accuracy"] ?? "")
            move.category = MoveCategory(dictValue: dict["category"] ?? "") ?? .varies
            move.maxPP = Int(dict["maxPP"] ?? "")
            move.power = Int(dict["power"] ?? "")
            move.pp = Int(dict["pp"] ?? "")
            move.targetAlly1 = Int(dict["targetAlly1"]!)! == 1
            move.targetAlly2 = Int(dict["targetAlly2"]!)! == 1
            move.targetEnemy1 = Int(dict["targetFoe1"]!)! == 1
            move.targetEnemy2 = Int(dict["targetFoe2"]!)! == 1
            move.targetEnemy3 = Int(dict["targetFoe3"]!)! == 1
            move.targetSelf = Int(dict["targetSelf"]!)! == 1
            move.targetDescription = dict["targetDescription"]!.removingQuotes()
            move.moveDescription = moveDescription

            let externalLinks = moveExternalLinkDict[sanitizedMoveName(moveName)]!
            move.bulbapediaURL = Helper.sanitizedURL(from: externalLinks["bulbapediaURL"]!)!
            move.pokemonDBURL = Helper.sanitizedURL(from: externalLinks["pokemonDBURL"]!)!


            moves[game] = move
        }

    // Copy most recent generation default game over to National
    if let existingMove = latestMove(name: moveName, moves: moves) {
        debugPrint("Copying move \(existingMove.name) over to national")
        let move = StoredMove(context: loaderState.context)
        move.name = existingMove.name
        move.index = existingMove.index
        move.type = existingMove.type
        move.generationIntroduced = existingMove.generationIntroduced
        move.game = .national
        move.accuracy = existingMove.accuracy
        move.category = existingMove.category
        move.maxPP = existingMove.maxPP
        move.power = existingMove.power
        move.pp = existingMove.pp
        move.targetAlly1 = existingMove.targetAlly1
        move.targetAlly2 = existingMove.targetAlly2
        move.targetEnemy1 = existingMove.targetEnemy1
        move.targetEnemy2 = existingMove.targetEnemy2
        move.targetEnemy3 = existingMove.targetEnemy3
        move.targetSelf = existingMove.targetSelf
        move.targetDescription = existingMove.targetDescription
        move.moveDescription = existingMove.moveDescription
        move.bulbapediaURL = existingMove.bulbapediaURL
        move.pokemonDBURL = existingMove.pokemonDBURL
        moves[.national] = move
    }

    loaderState.allMoves[key] = moves
}


// MARK: - Machines
print("--- Machines ---")
@MainActor
func processMachineTSV(filename: String, game: Game, machineType: MachineType) -> [Int: StoredMachine] {
    var machines: [Int: StoredMachine] = [:]
    for dict in loader.loadTSV(from: filename) {
        let move = loaderState.getMove(forName: dict["name"]!, game: game)!
        let number = Int(dict["number"]!)!
        let machine = StoredMachine(context: loaderState.context)
        machine.game = game
        machine.move = move
        machine.number = number
        machine.type = machineType
        machines[number] = machine
    }
    return machines
}

loaderState.allTMs[.red] = processMachineTSV(filename: "Research/TMs/Gen 1-Table 1.tsv", game: .red, machineType: .tm)
loaderState.allTMs[.blue] = processMachineTSV(filename: "Research/TMs/Gen 1-Table 1.tsv", game: .blue, machineType: .tm)
loaderState.allTMs[.yellow] = processMachineTSV(filename: "Research/TMs/Gen 1-Table 1.tsv", game: .yellow, machineType: .tm)
loaderState.allTMs[.gold] = processMachineTSV(filename: "Research/TMs/Gen 2-Table 1.tsv", game: .gold, machineType: .tm)
loaderState.allTMs[.silver] = processMachineTSV(filename: "Research/TMs/Gen 2-Table 1.tsv", game: .silver, machineType: .tm)
loaderState.allTMs[.crystal] = processMachineTSV(filename: "Research/TMs/Gen 2-Table 1.tsv", game: .crystal, machineType: .tm)
loaderState.allTMs[.ruby] = processMachineTSV(filename: "Research/TMs/Gen 3-Table 1.tsv", game: .ruby, machineType: .tm)
loaderState.allTMs[.sapphire] = processMachineTSV(filename: "Research/TMs/Gen 3-Table 1.tsv", game: .sapphire, machineType: .tm)
loaderState.allTMs[.emerald] = processMachineTSV(filename: "Research/TMs/Gen 3-Table 1.tsv", game: .emerald, machineType: .tm)
loaderState.allTMs[.fireRed] = processMachineTSV(filename: "Research/TMs/Gen 3-Table 1.tsv", game: .fireRed, machineType: .tm)
loaderState.allTMs[.leafGreen] = processMachineTSV(filename: "Research/TMs/Gen 3-Table 1.tsv", game: .leafGreen, machineType: .tm)
loaderState.allTMs[.diamond] = processMachineTSV(filename: "Research/TMs/Gen 4-Table 1.tsv", game: .diamond, machineType: .tm)
loaderState.allTMs[.pearl] = processMachineTSV(filename: "Research/TMs/Gen 4-Table 1.tsv", game: .pearl, machineType: .tm)
loaderState.allTMs[.platinum] = processMachineTSV(filename: "Research/TMs/Gen 4-Table 1.tsv", game: .platinum, machineType: .tm)
loaderState.allTMs[.heartGold] = processMachineTSV(filename: "Research/TMs/Gen 4-Table 1.tsv", game: .heartGold, machineType: .tm)
loaderState.allTMs[.soulSilver] = processMachineTSV(filename: "Research/TMs/Gen 4-Table 1.tsv", game: .soulSilver, machineType: .tm)
loaderState.allTMs[.black] = processMachineTSV(filename: "Research/TMs/Gen 5-Table 1.tsv", game: .black, machineType: .tm)
loaderState.allTMs[.white] = processMachineTSV(filename: "Research/TMs/Gen 5-Table 1.tsv", game: .white, machineType: .tm)
loaderState.allTMs[.black2] = processMachineTSV(filename: "Research/TMs/Gen 5-Table 1.tsv", game: .black2, machineType: .tm)
loaderState.allTMs[.white2] = processMachineTSV(filename: "Research/TMs/Gen 5-Table 1.tsv", game: .white2, machineType: .tm)
loaderState.allTMs[.x] = processMachineTSV(filename: "Research/TMs/XY-Table 1.tsv", game: .x, machineType: .tm)
loaderState.allTMs[.y] = processMachineTSV(filename: "Research/TMs/XY-Table 1.tsv", game: .y, machineType: .tm)
loaderState.allTMs[.omegaRuby] = processMachineTSV(filename: "Research/TMs/ORAS-Table 1.tsv", game: .omegaRuby, machineType: .tm)
loaderState.allTMs[.alphaSapphire] = processMachineTSV(filename: "Research/TMs/ORAS-Table 1.tsv", game: .alphaSapphire, machineType: .tm)
loaderState.allTMs[.sun] = processMachineTSV(filename: "Research/TMs/SMUSUM-Table 1.tsv", game: .sun, machineType: .tm)
loaderState.allTMs[.moon] = processMachineTSV(filename: "Research/TMs/SMUSUM-Table 1.tsv", game: .moon, machineType: .tm)
loaderState.allTMs[.ultraSun] = processMachineTSV(filename: "Research/TMs/SMUSUM-Table 1.tsv", game: .ultraSun, machineType: .tm)
loaderState.allTMs[.ultraMoon] = processMachineTSV(filename: "Research/TMs/SMUSUM-Table 1.tsv", game: .ultraMoon, machineType: .tm)
loaderState.allTMs[.letsGoPikachu] = processMachineTSV(filename: "Research/TMs/LGPLGE-Table 1.tsv", game: .letsGoPikachu, machineType: .tm)
loaderState.allTMs[.letsGoEevee] = processMachineTSV(filename: "Research/TMs/LGPLGE-Table 1.tsv", game: .letsGoEevee, machineType: .tm)
loaderState.allTMs[.sword] = processMachineTSV(filename: "Research/TMs/Gen 8-Table 1.tsv", game: .sword, machineType: .tm)
loaderState.allTMs[.shield] = processMachineTSV(filename: "Research/TMs/Gen 8-Table 1.tsv", game: .shield, machineType: .tm)
loaderState.allTMs[.brilliantDiamond] = processMachineTSV(filename: "Research/TMs/BDSP-Table 1.tsv", game: .brilliantDiamond, machineType: .tm)
loaderState.allTMs[.shiningPearl] = processMachineTSV(filename: "Research/TMs/BDSP-Table 1.tsv", game: .shiningPearl, machineType: .tm)
loaderState.allTMs[.scarlet] = processMachineTSV(filename: "Research/TMs/SV-Table 1.tsv", game: .scarlet, machineType: .tm)
loaderState.allTMs[.violet] = processMachineTSV(filename: "Research/TMs/SV-Table 1.tsv", game: .violet, machineType: .tm)

loaderState.allTMs[.national] = processMachineTSV(filename: "Research/TMs/SV-Table 1.tsv", game: .national, machineType: .tm)

loaderState.allHMs[.red] = processMachineTSV(filename: "Research/HMs/Gen 1-Table 1.tsv", game: .red, machineType: .hm)
loaderState.allHMs[.blue] = processMachineTSV(filename: "Research/HMs/Gen 1-Table 1.tsv", game: .blue, machineType: .hm)
loaderState.allHMs[.yellow] = processMachineTSV(filename: "Research/HMs/Gen 1-Table 1.tsv", game: .yellow, machineType: .hm)
loaderState.allHMs[.gold] = processMachineTSV(filename: "Research/HMs/Gen 2-Table 1.tsv", game: .gold, machineType: .hm)
loaderState.allHMs[.silver] = processMachineTSV(filename: "Research/HMs/Gen 2-Table 1.tsv", game: .silver, machineType: .hm)
loaderState.allHMs[.crystal] = processMachineTSV(filename: "Research/HMs/Gen 2-Table 1.tsv", game: .crystal, machineType: .hm)
loaderState.allHMs[.ruby] = processMachineTSV(filename: "Research/HMs/RSE-Table 1.tsv", game: .ruby, machineType: .hm)
loaderState.allHMs[.sapphire] = processMachineTSV(filename: "Research/HMs/RSE-Table 1.tsv", game: .sapphire, machineType: .hm)
loaderState.allHMs[.emerald] = processMachineTSV(filename: "Research/HMs/RSE-Table 1.tsv", game: .emerald, machineType: .hm)
loaderState.allHMs[.fireRed] = processMachineTSV(filename: "Research/HMs/FRLG-Table 1.tsv", game: .fireRed, machineType: .hm)
loaderState.allHMs[.leafGreen] = processMachineTSV(filename: "Research/HMs/FRLG-Table 1.tsv", game: .leafGreen, machineType: .hm)
loaderState.allHMs[.diamond] = processMachineTSV(filename: "Research/HMs/DPPt-Table 1.tsv", game: .diamond, machineType: .hm)
loaderState.allHMs[.pearl] = processMachineTSV(filename: "Research/HMs/DPPt-Table 1.tsv", game: .pearl, machineType: .hm)
loaderState.allHMs[.platinum] = processMachineTSV(filename: "Research/HMs/DPPt-Table 1.tsv", game: .platinum, machineType: .hm)
loaderState.allHMs[.heartGold] = processMachineTSV(filename: "Research/HMs/HGSS-Table 1.tsv", game: .heartGold, machineType: .hm)
loaderState.allHMs[.soulSilver] = processMachineTSV(filename: "Research/HMs/HGSS-Table 1.tsv", game: .soulSilver, machineType: .hm)
loaderState.allHMs[.black] = processMachineTSV(filename: "Research/HMs/Gen 5-Table 1.tsv", game: .black, machineType: .hm)
loaderState.allHMs[.white] = processMachineTSV(filename: "Research/HMs/Gen 5-Table 1.tsv", game: .white, machineType: .hm)
loaderState.allHMs[.black2] = processMachineTSV(filename: "Research/HMs/Gen 5-Table 1.tsv", game: .black2, machineType: .hm)
loaderState.allHMs[.white2] = processMachineTSV(filename: "Research/HMs/Gen 5-Table 1.tsv", game: .white2, machineType: .hm)
loaderState.allHMs[.x] = processMachineTSV(filename: "Research/HMs/XY-Table 1.tsv", game: .x, machineType: .hm)
loaderState.allHMs[.y] = processMachineTSV(filename: "Research/HMs/XY-Table 1.tsv", game: .y, machineType: .hm)
loaderState.allHMs[.omegaRuby] = processMachineTSV(filename: "Research/HMs/ORAS-Table 1.tsv", game: .omegaRuby, machineType: .hm)
loaderState.allHMs[.alphaSapphire] = processMachineTSV(filename: "Research/HMs/ORAS-Table 1.tsv", game: .alphaSapphire, machineType: .hm)

loaderState.allHMs[.national] = processMachineTSV(filename: "Research/HMs/ORAS-Table 1.tsv", game: .national, machineType: .hm)

loaderState.allTRs[.sword] = processMachineTSV(filename: "Research/TRs.tsv", game: .sword, machineType: .tr)
loaderState.allTRs[.shield] = processMachineTSV(filename: "Research/TRs.tsv", game: .shield, machineType: .tr)

loaderState.allTRs[.national] = processMachineTSV(filename: "Research/TRs.tsv", game: .national, machineType: .tr)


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
        return form
    }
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

// MARK: - Pokemon Moves
print("--- Pokemon Moves ---")
let asteriskCharacterSet = CharacterSet(charactersIn: "*")
let galarianSanitizedFormPokemon = ["Darmanitan"]
func sanitizedLevelForms(_ forms: [StoredPokemonForm], forFormName formName: String, pokemonName: String) -> [StoredPokemonForm] {
    var forms = forms
    if galarianSanitizedFormPokemon.contains(pokemonName) {
        if formName.contains("Galarian") {
            forms.removeAll(where: { $0.name.contains("Galarian") })
        } else {
            forms.removeAll(where: { !$0.name.contains("Galarian") })
        }
    } else if formName != pokemonName || forms.contains(where: { $0.name.contains("Galarian") || $0.name.contains("Alolan") }),
              let form = forms.first(where: { $0.name == formName }) {
        return [form]
    }
    return forms
}


// MARK: Level
print("Level")
let moveNameMappings = loader.loadTSV(from: "Research/MoveFormNameMappings.tsv")
func sanitizedLevelingForms(_ forms: [StoredPokemonForm], pokemonName: String, formFilter: String?) -> [StoredPokemonForm] {
    guard let formFilter = formFilter else { return forms }

    let filteredForms = forms.filter { $0.name.lowercased() == formFilter.lowercased() }
    if !filteredForms.isEmpty {
        return filteredForms
    } else if let mapping = moveNameMappings.first(where: { $0["name"] == pokemonName && $0["formFilter"]! == formFilter }) {
        let mappedFormNames = mapping["formNames"]!.trimmingCharacters(in: .alphanumerics.inverted).components(separatedBy: ",")
        return forms.filter { mappedFormNames.contains($0.name) }
    } else {
        return []
    }
}

@MainActor
func addLearnsetLevelEntry(
    level: Int,
    game: Game,
    move: StoredMove,
    pokemon: StoredPokemon,
    form: StoredPokemonForm
) {
    let debugKey = "\(pokemon.name) \(form.name) \(game.rawValue) \(move.name) \(level)"
    guard loaderState.levelLearnsetEntries[debugKey] == nil else {
        print(debugKey)
        print(loaderState.levelLearnsetEntries[debugKey]!)
        print(pokemon.name)
        print(form.name)
        print(game)
        print(move.name)
        fatalError()
    }

    let entry = StoredLearnsetEntry(context: loaderState.context)
    entry.level = level
    entry.move = move
    entry.form = form
    entry.game = game
    entry.learnsetType = .level
    loaderState.levelLearnsetEntries[debugKey] = entry
}

for (pokemonName, dict) in (loader.loadJSON(from: "Data/LearnsetLevel3.json") as! [String: [String: [String: [[String: String]]]]])
    .sorted(by: { $0.key < $1.key }) {
    guard !dict.isEmpty else { continue }
    for (_, gameDicts) in dict.sorted(by: { $0.key < $1.key }) {
        guard !gameDicts.isEmpty else { continue }
        for (gameAndFormKey, moveDicts) in gameDicts.sorted(by: { $0.key < $1.key }) {
            let components = gameAndFormKey.components(separatedBy: ".")
            let gameKey = components[0]
            let formFilter: String? = components.count > 1 ? components.dropFirst().joined(separator: ".") : nil

            let game = Game(rawValue: gameKey)!
            let pokemon = loaderState.getPokemon(forName: pokemonName, game: game)
            var forms = pokemon.forms
            guard !pokemon.forms.isEmpty else { print("\(PokedexNumberFormat.pokemonIndex.format(pokemon.index)) \(pokemonName): No forms found for \(pokemon.name) in game \(game)"); continue }
            forms = sanitizedLevelingForms(forms, pokemonName: pokemonName, formFilter: formFilter)
            if forms.isEmpty {
                print("\(pokemonName): No forms found for form name \(formFilter ?? "") in game \(game), skipping")
                continue
            }
            for form in forms {
                for moveDict in moveDicts {
                    let name = moveDict["name"]!
                    let level = Int(moveDict["level"]!.trimmingCharacters(in: asteriskCharacterSet)) ?? 1
                    guard let move = loaderState.getMove(forName: name, game: game) else {
                        continue
                    }

                    addLearnsetLevelEntry(
                        level: level,
                        game: game,
                        move: move,
                        pokemon: pokemon,
                        form: form
                    )
                }
            }
        }
    }
}


// MARK: Machine
print("Machine")

@MainActor
func addLearnsetMachineEntry(form: StoredPokemonForm, machine: StoredMachine, game: Game) {
    let entry = StoredLearnsetEntry(context: loaderState.context)
    entry.machine = machine
    entry.form = form
    entry.game = game
    entry.move = machine.move
    entry.learnsetType = .machine
}

for (pokemonName, dict) in (loader.loadJSON(from: "Data/LearnsetMachines3.json") as! [String: [String: [String: [String]]]])
    .sorted(by: { $0.key < $1.key }) {
    guard !dict.isEmpty else { continue }
    for (_, gameDicts) in dict.sorted(by: { $0.key < $1.key }) {
        guard !gameDicts.isEmpty else { continue }
        for (gameAndFormKey, machines) in gameDicts.sorted(by: { $0.key < $1.key }) {
            let components = gameAndFormKey.components(separatedBy: ".")
            let gameKey = components[0]
            let formFilter: String? = components.count > 1 ? components.dropFirst().joined(separator: ".") : nil
            let game = Game(rawValue: gameKey)!
            let pokemon = loaderState.getPokemon(forName: pokemonName, game: game)
            var forms = pokemon.forms
            guard !pokemon.forms.isEmpty else { print("\(PokedexNumberFormat.pokemonIndex.format(pokemon.index)) \(pokemonName): No forms found for form name \(formFilter ?? "") in game \(game)"); continue }
            forms = sanitizedLevelingForms(forms, pokemonName: pokemonName, formFilter: formFilter)
            guard !forms.isEmpty else { print("\(pokemonName): No forms found for form name \(formFilter ?? "") in game \(game)"); continue }
            for form in forms {
                for machine in machines {
                    let machineNumber = Int(machine.trimmingCharacters(in: .uppercaseLetters))!
                    let resolvedMachine: StoredMachine?
                    if machine.hasPrefix("TM") {
                        resolvedMachine = loaderState.allTMs[game]![machineNumber]
                    } else if machine.hasPrefix("HM") {
                        resolvedMachine = loaderState.allHMs[game]![machineNumber]
                    } else if machine.hasPrefix("TR") {
                        resolvedMachine = loaderState.allTRs[game]![machineNumber]
                    } else {
                        fatalError()
                    }
                    guard resolvedMachine != nil else { print("Could not find machine for \(machine) in game \(game)"); continue }
                    addLearnsetMachineEntry(form: form, machine: resolvedMachine!, game: game)
                }
            }
        }
    }
}


// MARK: Breeding
print("Breeding")

func correctBreedingName(_ name: String) -> String {
    guard name.lowercased().hasPrefix("Nidoran") else { return name }
    if name == "NidoranM" {
        return "Nidoran\u{2642}"
    } else if name == "Lycnaroc" {
        return "Lycanroc"
    } else if name == "Doduro" {
        return "Doduo"
    } else {
        return name
    }
}

@MainActor
func addLearnsetBreedingEntry(form: StoredPokemonForm, move: StoredMove, fathers: [StoredPokemon], game: Game) {
    let entry = StoredLearnsetEntry(context: loaderState.context)
    entry.form = form
    entry.move = move
    entry.fathers = fathers
    entry.game = game
    entry.learnsetType = .breeding
    loaderState.breedingLearnsetEntries.append(entry)
}

for (pokemonName, dict) in (loader.loadJSON(from: "Data/LearnsetBreeding.json") as! [String: [String: [String: [String]]]])
    .sorted(by: { $0.key < $1.key }) {
    for (generationKey, moveDicts) in dict.sorted(by: { $0.key < $1.key }) {
        let games = Game.allGames(forLearnsetValue: generationKey)!
        for game in games {
            let pokemon = loaderState.getPokemon(forName: pokemonName, game: game)
            let forms = pokemon.forms
            guard !forms.isEmpty else { continue }
            for (moveName, parentNames) in moveDicts.sorted(by: { $0.key < $1.key }) {
                guard let move = loaderState.getMove(forName: moveName, game: game) else {
                    continue
                }
                let fathers: [StoredPokemon] = parentNames
                    .filter {
                        $0 != "Missingno."
                        && $0 != "866"
                        && $0 != "Pokémon XD: Gale of Darkness"
                        && $0 != "File:664MS3.png"
                        && $0 != "File:666MS3.png"
                    }
                    .compactMap {
                        let fatherName = correctBreedingName($0)
                        let candidate = loaderState.getPokemon(forName: fatherName, game: game)
                        guard !candidate.forms.isEmpty else { return nil }
                        return candidate
                    }
                for form in forms {
                    addLearnsetBreedingEntry(form: form, move: move, fathers: fathers, game: game)
                }
            }
        }
    }
}


// MARK: Tutoring
print("Tutoring")

@MainActor
func addLearnsetTutoringEntry(form: StoredPokemonForm, move: StoredMove, game: Game) {
    let entry = StoredLearnsetEntry(context: loaderState.context)
    entry.form = form
    entry.move = move
    entry.game = game
    entry.learnsetType = .tutoring
}

for (pokemonName, dict) in (loader.loadJSON(from: "Data/LearnsetTutoring3.json") as! [String: [String: [String: [String]]]])
    .sorted(by: { $0.key < $1.key }) {
    guard !dict.isEmpty else { continue }
    for (_, gameDicts) in dict.sorted(by: { $0.key < $1.key }) {
        guard !gameDicts.isEmpty else { continue }
        for (gameAndFormKey, moveNames) in gameDicts.sorted(by: { $0.key < $1.key }) {
            let components = gameAndFormKey.components(separatedBy: ".")
            let gameKey = components[0]
            let formFilter: String? = components.count > 1 ? components.dropFirst().joined(separator: ".") : nil
            let game = Game(rawValue: gameKey)!
            let pokemon = loaderState.getPokemon(forName: pokemonName, game: game)
            var forms = pokemon.forms
            guard !pokemon.forms.isEmpty else { print("\(PokedexNumberFormat.pokemonIndex.format(pokemon.index)) \(pokemonName): No forms found for form name \(formFilter ?? "") in game \(game)"); continue }
            forms = sanitizedLevelingForms(forms, pokemonName: pokemonName, formFilter: formFilter)
            guard !forms.isEmpty else { print("\(pokemonName): No forms found for form name \(formFilter ?? "") in game \(game)"); continue }
            for form in forms {
                for moveName in moveNames {
                    guard let move = loaderState.getMove(forName: moveName, game: game) else {
                        continue
                    }
                    addLearnsetTutoringEntry(form: form, move: move, game: game)
                }
            }
        }
    }
}

@MainActor
func copyLearnsetEntry(_ source: StoredLearnsetEntry, form: StoredPokemonForm, game: Game) {
    let copy = StoredLearnsetEntry(context: loaderState.context)
    copy.form = form

    copy.game = game
    copy.level = source.level
    copy.move = loaderState.getMove(forName: source.move.name, game: game)!
    copy.learnsetType = source.learnsetType
    copy.fathers = source.fathers.map { loaderState.getPokemon(forName: $0.name, game: game) }
    copy.machine = source.machine
}

// If any forms have missing learnset data, copy them over from the main form
for (game, pokemon) in loaderState.allPokemon.keys.sorted().flatMap({
    loaderState.allPokemon[$0]!.sorted(by: { $0.key.databaseIndex < $1.key.databaseIndex })
}) {
    // We can have Pokemon with no forms, if they don't exist in the game,
    // they'll be cleaned up at the end of the script.
    guard let defaultForm = pokemon.forms.first, pokemon.forms.count > 1 else { continue }

    let defaultLearnset = defaultForm.z_learnsetEntries!.allObjects as! [StoredLearnsetEntry]
    for form in pokemon.forms.dropFirst() {
        let formLearnsetEntries = (form.z_learnsetEntries ?? .init()).allObjects as! [StoredLearnsetEntry]

        if !formLearnsetEntries.contains(where: { $0.learnsetType == .level }) {
            let defaultLevelLearnset = defaultLearnset.filter { $0.learnsetType == .level }

            for source in defaultLevelLearnset {
                copyLearnsetEntry(source, form: form, game: game)
            }
        }

        if !formLearnsetEntries.contains(where: { $0.learnsetType == .machine }) {
            let defaultMachineLearnset = defaultLearnset.filter { $0.learnsetType == .machine }

            for source in defaultMachineLearnset {
                copyLearnsetEntry(source, form: form, game: game)
            }
        }

        if !formLearnsetEntries.contains(where: { $0.learnsetType == .breeding }) {
            let defaultBreedingLearnset = defaultLearnset.filter { $0.learnsetType == .breeding }

            for source in defaultBreedingLearnset {
                copyLearnsetEntry(source, form: form, game: game)
            }
        }

        if !formLearnsetEntries.contains(where: { $0.learnsetType == .tutoring }) {
            let defaultTutoringLearnset = defaultLearnset.filter { $0.learnsetType == .tutoring }

            for source in defaultTutoringLearnset {
                copyLearnsetEntry(source, form: form, game: game)
            }
        }
    }
}

@MainActor
func copyMoves(from latestForm: StoredPokemonForm, to nationalForm: StoredPokemonForm) {
    let latestEntries = latestForm.z_learnsetEntries!.allObjects as! [StoredLearnsetEntry]
    for source in latestEntries {
        copyLearnsetEntry(source, form: nationalForm, game: .national)
    }
}

func latestPokemonForm(
    forFormName formName: String,
    gameToPokemon: [Game: StoredPokemon]
) -> StoredPokemonForm {
    for game in Game.allGamesNewestFirstExceptNational {
        guard let pokemon = gameToPokemon[game] else { continue }
        if let form = pokemon.forms.first(where: { $0.name == formName }) {
            return form
        }
    }
    fatalError()
}

// Copy moves to national
for (_, gameToPokemon) in loaderState.allPokemonByName.sorted(by: { $0.key < $1.key }) {
    let national = gameToPokemon[.national]!
    for nationalForm in national.forms {
        let latestForm = latestPokemonForm(forFormName: nationalForm.name, gameToPokemon: gameToPokemon)
        copyMoves(from: latestForm, to: nationalForm)
    }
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
let pokemonDBItems = try! JSONDecoder().decode([String: [String: String]].self, from: loader.loadJSONData(from: "Data/PokemonDBItems.json"))
let itemExternalLinksBulbapedia = loader.loadExternalLinksTSV(from: "Research/ItemExternalLinksBulbapedia.tsv")
let itemExternalLinksPokemonDB = loader.loadExternalLinksTSV(from: "Research/ItemExternalLinksPokemonDB.tsv")

func itemDescription(bulbapediaItem: BulbapediaItem, game: Game) -> String? {
    var candidates = [game]
    if game == .omegaRuby {
        candidates.append(.ruby)
    } else if game == .alphaSapphire {
        candidates.append(.sapphire)
    } else if [.brilliantDiamond, .shiningPearl].contains(game) {
        candidates.append(.sword)
        candidates.append(.shield)
    } else if [.red, .blue, .yellow].contains(game) {
        candidates.append(.gold)
        candidates.append(.crystal)
    }

    let keys = candidates.map(\.rawValue)

    guard let description = keys.compactMap({ bulbapediaItem.descriptions[$0] }).first else {
        print("Could not find Bulbapedia description for item \(bulbapediaItem.name), game: \(game)")
        return nil
    }
    return description
}

func itemDescriptionFromPokemonDB(name: String, game: Game) -> String? {
    var candidates = [game]
    if game == .omegaRuby {
        candidates.append(.ruby)
    } else if game == .alphaSapphire {
        candidates.append(.sapphire)
    }

    let keys = candidates.map(Game.pokemonDBKey)

    var name = name
    name = name.replacingOccurrences(of: "Bicycle", with: "Bike")

    guard let item = pokemonDBItems[name] else {
        print("Could not find PokemonDB item for name \(name)")
        return nil
    }

    guard let description = keys.compactMap({ item[$0] }).first else {
        print("Could not find PokemonDB description for item \(name), game: \(game)")
        return nil
    }
    return description
}

for bulbapediaItem in bulbapediaItems {
    print("Processing item \(bulbapediaItem.name)")

    for game in Game.allGamesNewestFirstExceptNational {
        let generationIntroduced = Generation(rawValue: Int(bulbapediaItem.generationIntroduced)!)!

        let bulbapediaItemInfo = bulbapediaItem.itemInfo(for: game)
        let key = sanitizedItemName(bulbapediaItem.name)

        guard !bulbapediaItem.name.lowercased().hasSuffix("berry"),
              loaderState.allItems[key]?[game] == nil,
              let itemDescription = itemDescriptionFromPokemonDB(name: bulbapediaItem.name, game: game)
                ?? itemDescription(bulbapediaItem: bulbapediaItem, game: game)?.removingQuotes() else {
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
    item.itemDescription = itemDescriptionFromPokemonDB(name: item.name, game: game) ?? dict["description"]!.removingQuotes()
    item.bulbapediaURL = URL(string: itemExternalLinksBulbapedia[sanitizedItemName(item.name)]!["bulbapediaURL"]!)!
    if let pokemonDBURLString = itemExternalLinksPokemonDB[sanitizedItemName(item.name)]?["pokemonDBURL"] {
        item.pokemonDBURL = URL(string: pokemonDBURLString)
    }

    let info = StoredBerryItemInfo(context: loaderState.context)
    info.itemDescription = itemDescriptionFromPokemonDB(name: item.name, game: game) ?? dict["description"]!.removingQuotes()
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
@MainActor
func latestEvolutionForNational(familyName: String) -> [StoredEvolution]? {
    guard let evolutions = loaderState.allEvolutions[familyName] else { return nil }
    for game in Game.allGamesNewestFirstExceptNational {
        if let evolution = evolutions[game] {
            return evolution
        }
    }
    return nil
}
@MainActor
func evolutionMethod(for name: String, data: String, game: Game) -> EvolutionMethod? {
    switch name {
    case "completeBattlePerformingAction":
        return .completeBattlePerformingAction(data)
    case "friendship":
        return .friendship
    case "levelUp":
        return .levelUp(Int(data)!)
    case "levelUpHoldingItem":
        guard let item = loaderState.getItem(forName: data, game: game) else {
            assertionFailure("Could not find item named \(data) in \(game)")
            return nil
        }
        return .levelUpHoldingItem(item)
    case "levelUpInArea":
        return .levelUpInArea(data)
    case "levelUpKnowingMove":
        guard let move = loaderState.getMove(forName: data, game: game) else {
            assertionFailure("Could not find move named \(data) in \(game)")
            return nil
        }
        return .levelUpKnowingMove(move)
    case "levelUpWithPartyMember":
        return .levelUpWithPartyMember(loaderState.getPokemon(forName: data, game: game))
    case "levelUpWithStats":
        return .levelUpWithStats(data)
    case "other":
        return .other(data)
    case "trade":
        return .trade
    case "tradeForPokemon":
        let pokemon = loaderState.getPokemon(forName: data, game: game)
        return .tradeForPokemon(pokemon)
    case "tradeHoldingItem":
        guard let item = loaderState.getItem(forName: data, game: game) else {
            assertionFailure("Could not find item named \(data) in \(game)")
            return nil
        }
        return .tradeHoldingItem(item)
    case "trainerAction":
        return .trainerAction(data)
    case "useItem":
        guard let item = loaderState.getItem(forName: data, game: game) else {
            assertionFailure("Could not find item named \(data) in \(game)")
            return nil
        }
        return .useItem(item)
    default:
        fatalError()
    }
}
@MainActor
func evolutionCondition(for name: String, data: String, game: Game) -> EvolutionCondition? {
    switch name {
    case "deviceHeldUpsideDown":
        return .deviceHeldUpsideDown
    case "gender":
        return .gender(Gender(rawValue: data)!)
    case "haveAbility":
        return .haveAbility(loaderState.getAbility(forName: data))
    case "other":
        return .other(data)
    case "partyMemberType":
        return .partyMemberType(PokemonType(rawValue: data)!)
    case "region":
        return .region(Region(rawValue: data.lowercased())!)
    case "timeOfDay":
        return .timeOfDay(TimeOfDay(rawValue: data.capitalized)!)
    case "weather":
        return .weather(Weather(rawValue: data)!)
    case "":
        return nil
    default:
        assertionFailure()
        return nil
    }
}
for dict in loader.loadTSV(from: "Research/Evolutions.tsv") {
    let familyName = dict["family"]!
    let gameFilter = dict["gameFilter"]!.components(separatedBy: ",").compactMap(Game.init(rawValue:))
    let excludeGames = dict["excludeGames"]!.components(separatedBy: ",").compactMap(Game.init(rawValue:))
    let baseName = dict["baseName"]!
    let baseFormName = dict["baseFormName"]!
    let targetName = dict["targetName"]!
    let targetFormName = dict["targetFormName"]!
    let methodName = dict["methodName"]!
    let methodData = dict["methodData"]!
    let requirementName = dict["requirementName"]!
    let requirementData = dict["requirementData"]!
    let requirementName2 = dict["requirementName2"]!
    let requirementData2 = dict["requirementData2"]!

    guard let basePokemons = loaderState.allPokemonByName[sanitizedName(baseName)],
          let targetPokemons = loaderState.allPokemonByName[sanitizedName(targetName)] else {
        debugPrint("Could not find evolution pair for base pokemon \(baseName) and target pokemon \(targetName), skipping")
        continue
    }

    var games = !gameFilter.isEmpty ? gameFilter : Array(basePokemons.keys)
    games = games.filter { !excludeGames.contains($0) }

    for game in games.sorted(by: >) { // Go in reverse game order, so we copy the latest data over to national
        let basePokemon = basePokemons[game]!
        guard let targetPokemon = targetPokemons[game] else {
            print("No target for \(basePokemon.name) in game \(game)")
            continue
        }

        guard let baseForm = baseFormName == "" ? basePokemon.forms.first : basePokemon.forms.first(where: { $0.name == baseFormName }),
              let targetForm = targetFormName == "" ? targetPokemon.forms.first : targetPokemon.forms.first(where: { $0.name == targetFormName }) else {
            continue
        }

        let evolution = StoredEvolution(context: loaderState.context)
        evolution.familyName = familyName
        evolution.game = game
        evolution.from = baseForm
        evolution.to = targetForm
        guard let method = evolutionMethod(for: methodName, data: methodData, game: game) else {
            debugPrint("Could not resolve evolution method for \(baseName).\(baseFormName)-\(targetName).\(targetFormName), method \(methodName).\(methodData) in game \(game), skipping")
            continue
        }
        evolution.method = method
        evolution.condition = evolutionCondition(for: requirementName, data: requirementData, game: game)
        evolution.condition2 = evolutionCondition(for: requirementName2, data: requirementData2, game: game)

        let key = familyName
        if var existingEvolutions = loaderState.allEvolutions[key] {
            var existingPerGame = existingEvolutions[game] ?? []

            if game == .national {
                // Prevent adding duplicate entries for national
                guard !existingPerGame.contains(where: {
                    existing in
                    existing.from.name == evolution.from.name && existing.to.name == evolution.to.name
                }) else {
                    continue
                }
            }

            existingPerGame.append(evolution)
            existingEvolutions[game] = existingPerGame
            loaderState.allEvolutions[key] = existingEvolutions
        } else {
            loaderState.allEvolutions[key] = [game: [evolution]]
        }
    }
}

loaderState.allPokemon.keys.sorted()
    .flatMap { loaderState.allPokemon[$0]!.sorted(by: { $0.key.databaseIndex < $1.key.databaseIndex }).map(\.value) }
    .flatMap { $0.forms }
    .forEach { form in
        form.evolutions = loaderState.allEvolutions[form.familyName]?[form.game]
    }


// MARK: - Cleanup
print("--- Cleanup ---")

// Cleanup Pokemon that don't have forms
loaderState.allPokemon.values
    .flatMap { $0.values }
    .filter { $0.forms.isEmpty }
    .forEach { loaderState.context.delete($0) }

// Cleanup BreedLearnsetEntry's that have no fathers
// This happens when the generation has the breeding move,
// but there are no fathers that exist in that game, and
// have been cleaned up in the Pokemon cleanup.
loaderState.breedingLearnsetEntries
    .filter { $0.fathers.isEmpty }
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
