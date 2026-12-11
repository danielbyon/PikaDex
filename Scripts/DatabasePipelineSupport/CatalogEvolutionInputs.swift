import Foundation
import PokedexCore
import SQLiteData

/// Evolution records and the family lists that display them. Some stored records have no list membership.
public struct CatalogEvolutionInputs {
    public let evolutions: [NativeEvolution]
    public let memberships: [NativeFormEvolution]

    public init(loader: Helper, reference: CatalogReferenceInputs, moves: [NativeMove]) throws {
        let rules = try loader.loadTSV(from: "Research/Evolutions.tsv").map(EvolutionRule.init)
        let lookup = try EvolutionLookup(loader: loader, reference: reference, moves: moves, rules: rules)
        var records: [NativeEvolution] = []
        var families: [Game: [String: [Int]]] = [:]
        var nationalPairs = Set<NationalPair>()

        for rule in rules {
            guard let sources = lookup.species[sanitizedName(rule.source)],
                  let targets = lookup.species[sanitizedName(rule.target)] else {
                throw PipelineError.generation("Unknown evolution species in \(rule.source) → \(rule.target)")
            }
            for game in rule.games {
                // The reference inputs include species placeholders for games in which the species has no forms.
                guard let from = sources[game]?.evolutionForm(named: rule.sourceForm),
                      let to = targets[game]?.evolutionForm(named: rule.targetForm) else { continue }
                let row = try lookup.record(for: rule, game: game, from: from.id, to: to.id, id: records.count + 1)
                records.append(row)

                // National keeps the first rule for these display names in the family list.
                // Later rules still have their own stored records and method relationships.
                if game == .national {
                    let pair = NationalPair(family: rule.family, from: from.name, to: to.name)
                    guard nationalPairs.insert(pair).inserted else { continue }
                }
                families[game, default: [:]][rule.family, default: []].append(row.id)
            }
        }
        evolutions = records
        var memberships: [NativeFormEvolution] = []
        for species in reference.pokemon {
            for input in species.forms {
                let form = input.form
                for id in families[species.game]?[form.familyName] ?? [] {
                    memberships.append(NativeFormEvolution(formID: form.id, evolutionID: id))
                }
            }
        }
        self.memberships = memberships
    }

    /// Call inside the catalog writer's transaction after inserting the referenced forms, moves and abilities.
    public func insert(into db: Database) throws {
        for start in stride(from: 0, to: evolutions.count, by: 100) {
            let batch = Array(evolutions[start..<min(start + 100, evolutions.count)])
            try NativeEvolution.insert { batch }.execute(db)
        }
        for start in stride(from: 0, to: memberships.count, by: 500) {
            let batch = Array(memberships[start..<min(start + 500, memberships.count)])
            try NativeFormEvolution.insert { batch }.execute(db)
        }
    }
}

private struct NationalPair: Hashable {
    let family: String
    let from: String
    let to: String
}

private extension CatalogReferenceInputs.PokemonInput {
    func evolutionForm(named name: String) -> NativePokemonForm? {
        if name.isEmpty { return forms.first?.form }
        return forms.first { $0.form.name == name }?.form
    }
}

private struct EvolutionRule {
    let family: String
    let games: [Game]
    let source: String
    let sourceForm: String
    let target: String
    let targetForm: String
    let method: String
    let data: String
    let condition: (name: String, data: String)
    let condition2: (name: String, data: String)

    var usesItem: Bool {
        ["levelUpHoldingItem", "tradeHoldingItem", "useItem"].contains(method)
    }

    init(_ row: [String: String]) throws {
        func field(_ name: String) throws -> String {
            guard let value = row[name] else { throw PipelineError.generation("Missing evolution column \(name)") }
            return value
        }
        func gameList(_ column: String) throws -> [Game] {
            try field(column).split(separator: ",").map {
                guard let game = Game(rawValue: String($0)) else {
                    throw PipelineError.generation("Unknown evolution dataset \($0) in \(column)")
                }
                return game
            }
        }
        let included = try gameList("gameFilter")
        let excluded = try Set(gameList("excludeGames"))
        games = (included.isEmpty ? Game.allCases : included).filter { !excluded.contains($0) }.sorted(by: >)
        family = try field("family")
        source = try field("baseName")
        sourceForm = try field("baseFormName")
        target = try field("targetName")
        targetForm = try field("targetFormName")
        method = try field("methodName")
        data = try field("methodData")
        condition = try (field("requirementName"), field("requirementData"))
        condition2 = try (field("requirementName2"), field("requirementData2"))
    }
}

private struct EvolutionLookup {
    var species: [String: [Game: CatalogReferenceInputs.PokemonInput]] = [:]
    private var moves: [String: [String: Int]] = [:]
    private let abilities: [String: String]
    private let items: [String: [Game: String]]

    init(loader: Helper, reference: CatalogReferenceInputs, moves: [NativeMove], rules: [EvolutionRule]) throws {
        for input in reference.pokemon {
            let key = sanitizedName(input.pokemon.name)
            guard species[key, default: [:]].updateValue(input, forKey: input.game) == nil else {
                throw PipelineError.generation("Ambiguous evolution species \(key) in \(input.game.rawValue)")
            }
        }
        let moveNames = Set(rules.filter { $0.method == "levelUpKnowingMove" }.map { sanitizedMoveName($0.data) })
        for move in moves {
            let key = sanitizedMoveName(move.name)
            guard moveNames.contains(key) else { continue }
            guard self.moves[key, default: [:]].updateValue(move.id, forKey: move.dataset) == nil else {
                throw PipelineError.generation("Ambiguous evolution move \(key) in \(move.dataset)")
            }
        }
        abilities = Dictionary(uniqueKeysWithValues: reference.abilities.map {
            (sanitizedName($0.ability.name), $0.ability.name)
        })
        let itemNames = Set(rules.filter(\.usesItem).map { sanitizedItemName($0.data) })
        items = try EvolutionItem.names(for: itemNames, loader: loader)
    }

    func record(for rule: EvolutionRule, game: Game, from: Int, to: Int, id: Int) throws -> NativeEvolution {
        var data = ""
        var moveID: Int?
        var pokemonID: Int?
        var itemName: String?
        switch rule.method {
        case "friendship", "trade":
            break
        case "completeBattlePerformingAction", "levelUpInArea", "levelUpWithStats", "other", "trainerAction":
            data = rule.data
        case "levelUp":
            guard let level = Int(rule.data) else { throw PipelineError.generation("Invalid evolution level \(rule.data)") }
            data = String(level)
        case "levelUpKnowingMove":
            guard let move = moves[sanitizedMoveName(rule.data)]?[game.rawValue] else {
                throw PipelineError.generation("Missing evolution move \(rule.data) in \(game.rawValue)")
            }
            moveID = move
        case "levelUpWithPartyMember", "tradeForPokemon":
            guard let target = species[CatalogLearnsets.speciesKey(for: rule.data)]?[game], !target.forms.isEmpty else {
                throw PipelineError.generation("Missing evolution partner \(rule.data) in \(game.rawValue)")
            }
            pokemonID = target.pokemon.id
        case "levelUpHoldingItem", "tradeHoldingItem", "useItem":
            guard let item = items[sanitizedItemName(rule.data)]?[game] else {
                throw PipelineError.generation("Missing evolution item \(rule.data) in \(game.rawValue)")
            }
            itemName = item
        default:
            throw PipelineError.generation("Unknown evolution method \(rule.method)")
        }
        let first = try condition(rule.condition)
        let second = try condition(rule.condition2)
        return NativeEvolution(
            id: id, dataset: game.rawValue, familyName: rule.family, fromFormID: from, toFormID: to,
            methodName: rule.method, methodData: data, conditionName: first?.name, conditionData: first?.data,
            conditionName2: second?.name, conditionData2: second?.data, moveID: moveID, pokemonID: pokemonID,
            abilityName: second?.ability ?? first?.ability, itemDataset: itemName == nil ? nil : game.rawValue, itemName: itemName
        )
    }

    private func condition(_ value: (name: String, data: String)) throws -> (name: String, data: String, ability: String?)? {
        let data: String?
        switch value.name {
        case "": return nil
        case "deviceHeldUpsideDown": data = ""
        case "other": data = value.data
        case "gender": data = Gender(rawValue: value.data)?.rawValue
        case "partyMemberType": data = PokemonType(rawValue: value.data)?.rawValue
        case "region": data = Region(rawValue: value.data.lowercased())?.rawValue
        case "timeOfDay": data = TimeOfDay(rawValue: value.data.capitalized)?.rawValue
        case "weather": data = Weather(rawValue: value.data)?.rawValue
        case "haveAbility":
            guard let ability = abilities[sanitizedName(value.data)] else {
                throw PipelineError.generation("Missing evolution ability \(value.data)")
            }
            return (value.name, "", ability)
        default: throw PipelineError.generation("Unknown evolution condition \(value.name)")
        }
        guard let data else { throw PipelineError.generation("Invalid evolution condition \(value.name): \(value.data)") }
        return (value.name, data, nil)
    }
}

/// Item descriptions determine which spelling the loader first admits for a game, such as "Upgrade" or "Up-Grade".
struct EvolutionItem: Decodable {
    let name: String
    let descriptions: [String: String]

    static func names(for requested: Set<String>, loader: Helper) throws -> [String: [Game: String]] {
        guard !requested.isEmpty else { return [:] }
        let decoder = JSONDecoder()
        let source = try decoder.decode([Self].self, from: loader.loadJSONData(from: "Data/BulbapediaItems.json"))
        let descriptions = try CatalogItemDescriptions(loader: loader)
        let released = Game.releasedGames
        var names: [String: [Game: String]] = [:]
        for item in source {
            let key = sanitizedItemName(item.name)
            guard requested.contains(key), !item.name.lowercased().hasSuffix("berry") else { continue }
            for game in released where names[key]?[game] == nil {
                if descriptions.description(for: item.name, game: game, bulbapedia: item.descriptions) != nil {
                    names[key, default: [:]][game] = item.name
                }
            }
        }
        if requested.contains(where: { $0.hasSuffix("berry") }) {
            for berry in loader.loadTSV(from: "Research/Berries.tsv") {
                guard let name = berry["name"], requested.contains(sanitizedItemName(name)) else { continue }
                guard let game = berry["game"].flatMap(Game.init(rawValue:)) else {
                    throw PipelineError.generation("Invalid berry dataset for evolution item \(name)")
                }
                names[sanitizedItemName(name), default: [:]][game] = name
            }
        }
        for key in requested {
            guard var byGame = names[key], let source = released.lazy.compactMap({ byGame[$0] }).first else { continue }
            byGame[.national] = source
            if byGame[.scarlet] == nil {
                byGame[.scarlet] = source
                byGame[.violet] = source
            }
            names[key] = byGame
        }
        return names
    }
}

/// Both loaders admit an item spelling in a game when at least one source supplies a description.
public struct CatalogItemDescriptions {
    private let pokemonDB: [String: [String: String]]

    public init(loader: Helper) throws {
        pokemonDB = try JSONDecoder().decode(
            [String: [String: String]].self, from: loader.loadJSONData(from: "Data/PokemonDBItems.json")
        )
    }

    public func description(for name: String, game: Game, bulbapedia: [String: String],
                            reportMissing: (String) -> Void = { _ in }) -> String? {
        if let text = pokemonDBDescription(for: name, game: game, reportMissing: reportMissing) { return text }
        var candidates = remakeCandidates(for: game)
        switch game {
        case .brilliantDiamond, .shiningPearl: candidates += [.sword, .shield]
        case .red, .blue, .yellow: candidates += [.gold, .crystal]
        default: break
        }
        if let text = candidates.lazy.compactMap({ bulbapedia[$0.rawValue] }).first {
            return text.removingQuotes()
        }
        reportMissing("Could not find Bulbapedia description for item \(name), game: \(game)")
        return nil
    }

    /// Berry descriptions use their own fallback text when PokémonDB has no entry.
    public func pokemonDBDescription(for name: String, game: Game, reportMissing: (String) -> Void = { _ in }) -> String? {
        let dbName = name.replacingOccurrences(of: "Bicycle", with: "Bike")
        guard let item = pokemonDB[dbName] else {
            reportMissing("Could not find PokemonDB item for name \(dbName)")
            return nil
        }
        guard let text = remakeCandidates(for: game).lazy.compactMap({ item[Self.pokemonDBKey($0)] }).first else {
            reportMissing("Could not find PokemonDB description for item \(dbName), game: \(game)")
            return nil
        }
        return text
    }

    private func remakeCandidates(for game: Game) -> [Game] {
        switch game {
        case .omegaRuby: [game, .ruby]
        case .alphaSapphire: [game, .sapphire]
        default: [game]
        }
    }

    private static func pokemonDBKey(_ game: Game) -> String {
        switch game {
        case .red: "Gold"
        case .blue: "Silver"
        case .yellow: "Crystal"
        case .omegaRuby: "O.Ruby"
        case .alphaSapphire: "A.Sapphire"
        case .letsGoPikachu: "L.G. Pikachu"
        case .letsGoEevee: "L.G. Eevee"
        case .brilliantDiamond: "B.Diamond"
        case .shiningPearl: "S.Pearl"
        case .legendsArceus, .national: "Sword"
        default: game.title
        }
    }
}
