import Foundation
import PokedexCore
import SQLiteData

/// Move details and machine assignments from the reviewed exports. Both catalog writers
/// use these values so that a missing description or a reused TM number resolves alike.
public struct CatalogMoveInputs {
    public let moves: [NativeMove]
    public let machines: [NativeMachine]

    public init(loader: Helper) throws {
        let source = try JSONDecoder().decode([String: [String: String]].self,
                                               from: loader.loadJSONData(from: "Data/Moves.json"))
        let links = loader.loadExternalLinksTSV(from: "Research/MoveExternalLinks.tsv")
        var generated: [NativeMove] = []
        var ids: [String: [Game: Int]] = [:]
        for (name, fields) in source.sorted(by: { $0.key < $1.key }) {
            let lookup = sanitizedMoveName(name)
            guard ids[lookup] == nil else { throw PipelineError.generation("Ambiguous move name: \(name)") }
            ids[lookup] = [:]
            let detail = try MoveDetail(name: name, fields: fields, links: links[lookup])
            let descriptions = Self.descriptions(fields, introduced: detail.generation)
            for (game, description) in descriptions.sorted(by: { $0.key < $1.key }) {
                let move = detail.row(id: generated.count + 1, game: game, description: description)
                generated.append(move)
                ids[lookup, default: [:]][game] = move.id
            }
        }
        moves = generated

        var assignments: [NativeMachine] = []
        for (type, path, games) in Self.machineSources {
            let records = loader.loadTSV(from: path)
            for game in games {
                var numbers = Set<Int>()
                for record in records {
                    guard let name = record["name"], let number = record["number"].flatMap(Int.init),
                          let move = ids[sanitizedMoveName(name)]?[game], numbers.insert(number).inserted else {
                        throw PipelineError.generation("Unresolved or duplicate machine in \(path) for \(game.rawValue): \(record)")
                    }
                    assignments.append(NativeMachine(id: assignments.count + 1, dataset: game.rawValue,
                                                     type: type.intValue, number: number, moveID: move))
                }
            }
        }
        machines = assignments
    }

    /// A released game inherits the most recent available text. National takes the
    /// first available game in the latest generation containing the move.
    static func descriptions(_ fields: [String: String], introduced: Generation) -> [Game: String] {
        var descriptions: [Game: String] = [:]
        for generation in Generation.releasedCases where generation >= introduced {
            for game in generation.games {
                let description: String?
                if generation == .i {
                    description = "This move has no description in \(game.title)."
                } else {
                    description = fields[game.rawValue] ?? descriptions.keys.max().flatMap { descriptions[$0] }
                }
                if let description { descriptions[game] = description }
            }
        }
        for generation in Generation.releasedCasesLatestFirst {
            if let game = generation.games.first(where: { descriptions[$0] != nil }) {
                descriptions[.national] = descriptions[game]
                break
            }
        }
        return descriptions
    }

    /// Each released game uses its published table. National uses the last published
    /// source for each machine kind, which differs for TMs, HMs and TRs.
    private static var machineSources: [(MachineType, String, [Game])] {
        [
            (.tm, "Research/TMs/Gen 1-Table 1.tsv", [.red, .blue, .yellow]),
            (.tm, "Research/TMs/Gen 2-Table 1.tsv", [.gold, .silver, .crystal]),
            (.tm, "Research/TMs/Gen 3-Table 1.tsv", [.ruby, .sapphire, .emerald, .fireRed, .leafGreen]),
            (.tm, "Research/TMs/Gen 4-Table 1.tsv", [.diamond, .pearl, .platinum, .heartGold, .soulSilver]),
            (.tm, "Research/TMs/Gen 5-Table 1.tsv", [.black, .white, .black2, .white2]),
            (.tm, "Research/TMs/XY-Table 1.tsv", [.x, .y]),
            (.tm, "Research/TMs/ORAS-Table 1.tsv", [.omegaRuby, .alphaSapphire]),
            (.tm, "Research/TMs/SMUSUM-Table 1.tsv", [.sun, .moon, .ultraSun, .ultraMoon]),
            (.tm, "Research/TMs/LGPLGE-Table 1.tsv", [.letsGoPikachu, .letsGoEevee]),
            (.tm, "Research/TMs/Gen 8-Table 1.tsv", [.sword, .shield]),
            (.tm, "Research/TMs/BDSP-Table 1.tsv", [.brilliantDiamond, .shiningPearl]),
            (.tm, "Research/TMs/SV-Table 1.tsv", [.scarlet, .violet, .national]),
            (.hm, "Research/HMs/Gen 1-Table 1.tsv", [.red, .blue, .yellow]),
            (.hm, "Research/HMs/Gen 2-Table 1.tsv", [.gold, .silver, .crystal]),
            (.hm, "Research/HMs/RSE-Table 1.tsv", [.ruby, .sapphire, .emerald]),
            (.hm, "Research/HMs/FRLG-Table 1.tsv", [.fireRed, .leafGreen]),
            (.hm, "Research/HMs/DPPt-Table 1.tsv", [.diamond, .pearl, .platinum]),
            (.hm, "Research/HMs/HGSS-Table 1.tsv", [.heartGold, .soulSilver]),
            (.hm, "Research/HMs/Gen 5-Table 1.tsv", [.black, .white, .black2, .white2]),
            (.hm, "Research/HMs/XY-Table 1.tsv", [.x, .y]),
            (.hm, "Research/HMs/ORAS-Table 1.tsv", [.omegaRuby, .alphaSapphire, .national]),
            (.tr, "Research/TRs.tsv", [.sword, .shield, .national]),
        ]
    }
}

private struct MoveDetail {
    let name: String
    let number: Int
    let generation: Generation
    let type: PokemonType
    let category: MoveCategory
    let accuracy, power, pp, maxPP: Int
    let targetSelf, ally1, ally2, enemy1, enemy2, enemy3: Bool
    let targetDescription, bulbapediaURL, pokemonDBURL: String

    init(name: String, fields: [String: String], links: [String: String]?) throws {
        let generations: [String: Generation] = ["Generation I": .i, "Generation II": .ii, "Generation III": .iii,
            "Generation IV": .iv, "Generation V": .v, "Generation VI": .vi, "Generation VII": .vii,
            "Generation VIII": .viii, "Generation IX": .ix, "National": .all]
        func flag(_ key: String) throws -> Bool {
            guard let value = fields[key].flatMap(Int.init) else {
                throw PipelineError.generation("Invalid \(key) for move \(name)")
            }
            return value == 1
        }
        guard let number = fields["number"].flatMap(Int.init),
              let generation = fields["generationIntroduced"].flatMap({ generations[$0] }),
              let type = fields["type"].flatMap(PokemonType.init(rawValue:)),
              let description = fields["targetDescription"],
              let bulbapedia = links?["bulbapediaURL"].flatMap(Helper.sanitizedURL(from:)),
              let pokemonDB = links?["pokemonDBURL"].flatMap(Helper.sanitizedURL(from:)) else {
            throw PipelineError.generation("Incomplete reviewed move details for \(name)")
        }
        self.name = name
        self.number = number
        self.generation = generation
        self.type = type
        self.category = MoveCategory(rawValue: fields["category"]?.lowercased() ?? "") ?? .varies
        // The legacy scalar setters persist missing numeric input as zero.
        accuracy = fields["accuracy"].flatMap(Int.init) ?? 0
        power = fields["power"].flatMap(Int.init) ?? 0
        pp = fields["pp"].flatMap(Int.init) ?? 0
        maxPP = fields["maxPP"].flatMap(Int.init) ?? 0
        targetSelf = try flag("targetSelf")
        ally1 = try flag("targetAlly1")
        ally2 = try flag("targetAlly2")
        enemy1 = try flag("targetFoe1")
        enemy2 = try flag("targetFoe2")
        enemy3 = try flag("targetFoe3")
        targetDescription = description.removingQuotes()
        bulbapediaURL = bulbapedia.absoluteString
        pokemonDBURL = pokemonDB.absoluteString
    }

    func row(id: Int, game: Game, description: String) -> NativeMove {
        NativeMove(id: id, dataset: game.rawValue, moveIndex: number, name: name,
                   canonicalName: name.normalizedForSearch, type: type.rawValue, category: category.rawValue,
                   generationIntroduced: generation.rawValue, accuracy: accuracy, power: power, pp: pp,
                   maxPP: maxPP, priority: 0, moveDescription: description, targetDescription: targetDescription,
                   targetSelf: targetSelf, targetAlly1: ally1, targetAlly2: ally2, targetEnemy1: enemy1,
                   targetEnemy2: enemy2, targetEnemy3: enemy3, bulbapediaURL: bulbapediaURL, pokemonDBURL: pokemonDBURL)
    }
}
