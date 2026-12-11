import Foundation
import GRDB
import PokedexCore
import SQLiteData

/// Expands one species at a time. Entry and father IDs belong to the supplied catalog inputs.
public enum CatalogLearnsets {
    public static func generate(
        loader: Helper, reference: CatalogReferenceInputs, moves: CatalogMoveInputs,
        emit: (NativeLearnsetEntry, [Int]) throws -> Void
    ) throws {
        let generator = try LearnsetGenerator(loader: loader, pokemon: reference.pokemon, moveRows: moves.moves,
                                              machineRows: moves.machines)
        try generator.generate(emit: emit)
    }

    /// Inserts entries before their father links inside the caller's catalog transaction.
    public static func insert(
        into db: Database, loader: Helper, reference: CatalogReferenceInputs, moves: CatalogMoveInputs
    ) throws {
        var entries: [NativeLearnsetEntry] = []
        var fathers: [NativeLearnsetFather] = []
        func flush() throws {
            guard !entries.isEmpty else { return }
            try NativeLearnsetEntry.insert { entries }.execute(db)
            for start in stride(from: 0, to: fathers.count, by: 400) {
                let batch = Array(fathers[start..<min(start + 400, fathers.count)])
                try NativeLearnsetFather.insert { batch }.execute(db)
            }
            entries.removeAll(keepingCapacity: true)
            fathers.removeAll(keepingCapacity: true)
        }
        try generate(loader: loader, reference: reference, moves: moves) { entry, ids in
            entries.append(entry)
            fathers.append(contentsOf: ids.map { NativeLearnsetFather(entryID: entry.id, pokemonID: $0) })
            if entries.count == 128 || fathers.count >= 400 { try flush() }
        }
        try flush()
    }

    /// The reviewed exports contain these spellings in learner and father names.
    public static func speciesKey(for name: String) -> String {
        switch name {
        case "Boltound": return "boltund"
        case "Shifty": return "shiftry"
        case "Grimmsanrl": return "grimmsnarl"
        case "Lycnaroc": return "lycanroc"
        case "Pinchurchin": return "pincurchin"
        case "NidoranM": return "nidoran♂"
        case "Mamectric": return "manectric"
        case "Doduro": return "doduo"
        default: return sanitizedName(name)
        }
    }
}

private typealias PokemonInput = CatalogReferenceInputs.PokemonInput
private typealias Games = [Game: PokemonInput]

private struct MachineKey: Hashable {
    let game: Game
    let type: MachineType
    let number: Int
}

/// Resolves catalog identities once, then decodes and releases each species group after emission.
struct LearnsetGenerator {
    private let loader: Helper
    fileprivate var species: [String: Games] = [:]
    fileprivate var moves: [String: [Game: Int]] = [:]
    fileprivate var machines: [MachineKey: NativeMachine] = [:]
    fileprivate var nationalMove: [Int: Int] = [:]
    fileprivate var nationalFather: [Int: Int] = [:]
    fileprivate var mappings: [String: [String: Set<String>]] = [:]

    init(loader: Helper, pokemon: [CatalogReferenceInputs.PokemonInput], moveRows: [NativeMove],
         machineRows: [NativeMachine]) throws {
        self.loader = loader
        for input in pokemon {
            let name = sanitizedName(input.pokemon.name)
            guard species[name, default: [:]].updateValue(input, forKey: input.game) == nil else {
                throw PipelineError.generation("Ambiguous species \(name) in \(input.game.rawValue)")
            }
            let names = input.forms.map { $0.form.name.lowercased() }
            guard Set(names).count == names.count else {
                throw PipelineError.generation("Ambiguous form of \(name) in \(input.game.rawValue)")
            }
        }
        for (name, games) in species {
            guard let national = games[.national] else { throw PipelineError.generation("Missing National species \(name)") }
            if !national.forms.isEmpty {
                for input in games.values { nationalFather[input.pokemon.id] = national.pokemon.id }
            }
        }
        var moveGames: [Int: String] = [:]
        for move in moveRows {
            let name = sanitizedMoveName(move.name)
            guard let game = Game(rawValue: move.dataset),
                  moves[name, default: [:]].updateValue(move.id, forKey: game) == nil,
                  moveGames.updateValue(move.dataset, forKey: move.id) == nil else {
                throw PipelineError.generation("Invalid or ambiguous move \(move.name) in \(move.dataset)")
            }
        }
        for (name, games) in moves {
            guard let national = games[.national] else { throw PipelineError.generation("Missing National move \(name)") }
            for id in games.values { nationalMove[id] = national }
        }
        for machine in machineRows {
            guard let game = Game(rawValue: machine.dataset), let type = MachineType(intValue: machine.type),
                  moveGames[machine.moveID] == machine.dataset,
                  machines.updateValue(machine, forKey: MachineKey(game: game, type: type, number: machine.number)) == nil else {
                throw PipelineError.generation("Invalid or ambiguous machine \(machine.number) in \(machine.dataset)")
            }
        }
        for row in loader.loadTSV(from: "Research/MoveFormNameMappings.tsv") {
            guard let name = row["name"], let filter = row["formFilter"], let names = row["formNames"] else {
                throw PipelineError.generation("Incomplete MoveFormNameMappings row: \(row)")
            }
            let mapped = Set(names.trimmingCharacters(in: .alphanumerics.inverted).components(separatedBy: ","))
            guard mappings[name, default: [:]].updateValue(mapped, forKey: filter) == nil else {
                throw PipelineError.generation("Ambiguous form mapping for \(name), \(filter)")
            }
        }
    }

    func generate(emit: (NativeLearnsetEntry, [Int]) throws -> Void) throws {
        // An empty SQLite filename opens a private temporary database that SQLite deletes on close.
        // Its index groups the four source files even when their species keys use different spellings.
        let scratch = try DatabaseQueue(path: "")
        defer { try? scratch.close() }
        try scratch.write { db in
            try db.execute(sql: """
                CREATE TABLE source(species TEXT, method TEXT, name TEXT, body TEXT NOT NULL,
                                    PRIMARY KEY(species, method)) WITHOUT ROWID
                """)
            for (method, filename) in [(LearnsetType.level, "LearnsetLevel3"), (.machine, "LearnsetMachines3"),
                                       (.tutoring, "LearnsetTutoring3"), (.breeding, "LearnsetBreeding")] {
                let path = "Data/\(filename).json"
                let data = loader.loadJSONData(from: path)
                guard let json = String(data: data, encoding: .utf8),
                      try String.fetchOne(db, sql: "SELECT json_type(?)", arguments: [json]) == "object" else {
                    throw PipelineError.generation("Expected a species dictionary in \(path)")
                }
                let groups = try Row.fetchCursor(db, sql: "SELECT key, type, value FROM json_each(?)", arguments: [json])
                let insert = try db.makeStatement(sql: "INSERT INTO source VALUES (?, ?, ?, ?)")
                while let group = try groups.next() {
                    let name: String = group["key"]
                    let key = CatalogLearnsets.speciesKey(for: name)
                    guard species[key] != nil, group["type"] as String == "object" else {
                        throw PipelineError.generation("Unknown species or invalid group for \(name) in \(path)")
                    }
                    do {
                        try insert.execute(arguments: [key, method.rawValue, name, group["value"] as String])
                    } catch {
                        throw PipelineError.generation("Could not index \(name) in \(path): \(error)")
                    }
                }
            }
        }
        try scratch.read { db in
            var nextID = 1
            let groups = try db.makeStatement(sql: "SELECT method, name, CAST(body AS BLOB) AS body FROM source WHERE species = ? ORDER BY method")
            for key in species.keys.sorted() {
                try autoreleasepool {
                    guard let games = species[key] else { return }
                    var group = SpeciesLearnsets(games: games, lookup: self)
                    let rows = try Row.fetchCursor(groups, arguments: [key])
                    while let row = try rows.next() {
                        let name: String = row["name"]
                        guard let method = LearnsetType(rawValue: row["method"]) else {
                            throw PipelineError.generation("Unknown learnset method for \(name)")
                        }
                        do {
                            try group.read(row["body"] as Data, method: method, speciesName: name)
                        } catch {
                            throw PipelineError.generation("\(name) \(method.rawValue) learnset: \(error)")
                        }
                    }
                    try group.finish(nextID: &nextID, emit: emit)
                }
            }
        }
    }

    fileprivate func move(_ name: String, in game: Game) throws -> Int? {
        guard let games = moves[sanitizedMoveName(name)] else { throw PipelineError.generation("Unknown move \(name)") }
        return games[game]
    }

    fileprivate func fathers(_ names: [String], in game: Game) throws -> [Int] {
        var ids = Set<Int>()
        for name in names {
            switch name {
            case "Missingno.", "866", "Pokémon XD: Gale of Darkness", "File:664MS3.png", "File:666MS3.png":
                continue
            default:
                guard let father = species[CatalogLearnsets.speciesKey(for: name)]?[game] else {
                    throw PipelineError.generation("Unknown father \(name) in \(game.rawValue)")
                }
                if !father.forms.isEmpty { ids.insert(father.pokemon.id) }
            }
        }
        return ids.sorted()
    }
}

private struct Acquisition {
    let moveID: Int
    var level = 0
    var machineID: Int?
    var fathers: [Int] = []
}

private struct LevelMove: Decodable {
    let name: String
    let level: String
}

private typealias FormLearnset = [LearnsetType: [Acquisition]]

private struct SpeciesLearnsets {
    let games: Games
    let lookup: LearnsetGenerator
    private var entries: [Int: FormLearnset] = [:]

    init(games: Games, lookup: LearnsetGenerator) {
        self.games = games
        self.lookup = lookup
    }

    mutating func read(_ data: Data, method: LearnsetType, speciesName: String) throws {
        let decoder = JSONDecoder()
        let lookup = self.lookup
        switch method {
        case .level:
            let source = try decoder.decode([String: [String: [LevelMove]]].self, from: data)
            try readForms(source, method: method, name: speciesName) { item, game in
                let level = Int(item.level.trimmingCharacters(in: CharacterSet(charactersIn: "*"))) ?? 1
                guard Int16(exactly: level) != nil else { throw PipelineError.generation("Invalid level \(level)") }
                return try lookup.move(item.name, in: game).map { Acquisition(moveID: $0, level: level) }
            }
        case .machine, .tutoring:
            let source = try decoder.decode([String: [String: [String]]].self, from: data)
            try readForms(source, method: method, name: speciesName) { value, game in
                if method == .tutoring { return try lookup.move(value, in: game).map { Acquisition(moveID: $0) } }
                guard let type = MachineType(rawValue: String(value.prefix(2))),
                      let number = Int(value.dropFirst(2)) else { throw PipelineError.generation("Invalid machine \(value)") }
                return lookup.machines[MachineKey(game: game, type: type, number: number)].map {
                    Acquisition(moveID: $0.moveID, machineID: $0.id)
                }
            }
        case .breeding:
            let source = try decoder.decode([String: [String: [String]]].self, from: data)
            for (alias, moves) in source.sorted(by: { $0.key < $1.key }) {
                guard let expanded = Game.allGames(forLearnsetValue: alias) else {
                    throw PipelineError.generation("Unknown breeding game \(alias)")
                }
                for game in expanded {
                    guard let input = games[game] else { throw PipelineError.generation("Missing \(speciesName) in \(game)") }
                    guard !input.forms.isEmpty else { continue }
                    var rows: [Acquisition] = []
                    for (name, fathers) in moves.sorted(by: { $0.key < $1.key }) {
                        if let move = try lookup.move(name, in: game) {
                            rows.append(try Acquisition(moveID: move, fathers: lookup.fathers(fathers, in: game)))
                        }
                    }
                    for form in input.forms {
                        entries[form.form.id, default: [:]][method, default: []].append(contentsOf: rows)
                    }
                }
            }
        }
    }

    private mutating func readForms<Item>(
        _ source: [String: [String: [Item]]], method: LearnsetType, name: String,
        resolve: (Item, Game) throws -> Acquisition?
    ) throws {
        for (_, byGame) in source.sorted(by: { $0.key < $1.key }) {
            for (key, items) in byGame.sorted(by: { $0.key < $1.key }) {
                let parts = key.split(separator: ".", maxSplits: 1, omittingEmptySubsequences: false)
                guard let first = parts.first, let game = Game(rawValue: String(first)), let input = games[game] else {
                    throw PipelineError.generation("Unknown learnset game \(key) for \(name)")
                }
                var forms = input.forms
                if parts.count == 2 {
                    let filter = String(parts[1])
                    let exact = forms.filter { $0.form.name.lowercased() == filter.lowercased() }
                    if exact.isEmpty {
                        let mapped = lookup.mappings[name]?[filter] ?? []
                        forms = forms.filter { mapped.contains($0.form.name) }
                    } else {
                        forms = exact
                    }
                }
                guard !forms.isEmpty else { continue }
                let rows = try items.compactMap { try resolve($0, game) }
                for form in forms {
                    entries[form.form.id, default: [:]][method, default: []].append(contentsOf: rows)
                }
            }
        }
    }

    mutating func finish(nextID: inout Int, emit: (NativeLearnsetEntry, [Int]) throws -> Void) throws {
        // The first released game with the exact form wins, even if that form has no entries.
        var latestByName: [String: Int] = [:]
        for game in Game.releasedGames {
            guard let input = games[game], let first = input.forms.first else { continue }
            let primary = entries[first.form.id] ?? [:]
            for form in input.forms {
                let id = form.form.id
                if latestByName[form.form.name] == nil { latestByName[form.form.name] = id }
                for method in LearnsetType.allCases {
                    let own = entries[id]?[method] ?? []
                    let inherited = own.isEmpty && id != first.form.id
                    let rows = inherited ? primary[method] ?? [] : own
                    if inherited { entries[id, default: [:]][method] = rows }
                    try publish(rows, method: method, game: game, formID: id,
                                original: !inherited, nextID: &nextID, emit: emit)
                }
            }
        }
        for form in games[.national]?.forms ?? [] {
            guard let latest = latestByName[form.form.name] else {
                throw PipelineError.generation("Missing released form for National \(form.form.name) (species \(form.form.pokemonID))")
            }
            for method in LearnsetType.allCases {
                try publish(entries[latest]?[method] ?? [], method: method, game: .national,
                            formID: form.form.id, original: false, nextID: &nextID, emit: emit)
            }
        }
    }

    private func publish(
        _ rows: [Acquisition], method: LearnsetType, game: Game, formID: Int, original: Bool,
        nextID: inout Int, emit: (NativeLearnsetEntry, [Int]) throws -> Void
    ) throws {
        var levelsByMove: [Int: Set<Int>] = [:]
        for row in rows {
            // Empty originals take part in inheritance and National selection before cleanup.
            if original && method == .breeding && row.fathers.isEmpty { continue }
            var move = row.moveID
            var fathers = row.fathers
            if game == .national {
                guard let national = lookup.nationalMove[move] else {
                    throw PipelineError.generation("Missing National destination for move \(move) on form \(formID)")
                }
                move = national
                fathers = try fathers.map { id in
                    guard let national = lookup.nationalFather[id] else {
                        throw PipelineError.generation("Missing National father for Pokémon \(id) on form \(formID)")
                    }
                    return national
                }.sorted()
            }
            if method == .level, !levelsByMove[move, default: []].insert(row.level).inserted {
                throw PipelineError.generation("Duplicate level \(row.level) for move \(move) on \(game.rawValue) form \(formID)")
            }
            let entry = NativeLearnsetEntry(id: nextID, dataset: game.rawValue, method: method.rawValue,
                                            level: row.level, formID: formID, moveID: move, machineID: row.machineID)
            try emit(entry, fathers)
            nextID += 1
        }
    }
}

private extension Game {
    static func allGames(forLearnsetValue learnsetValue: String) -> [Game]? {
        switch learnsetValue {
        case "gen1": return Generation.i.games
        case "gen2": return Generation.ii.games
        case "gen3": return Generation.iii.games
        case "gen4": return Generation.iv.games
        case "gen5": return Generation.v.games
        case "gen6": return Generation.vi.games
        case "gen7": return Generation.vii.games
        case "gen8": return Generation.viii.games
        case "gen9": return Generation.ix.games
        case "red": return [.red]
        case "blue": return [.blue]
        case "yellow": return [.yellow]
        case "gold": return [.gold]
        case "silver": return [.silver]
        case "crystal": return [.crystal]
        case "ruby": return [.ruby]
        case "sapphire": return [.sapphire]
        case "emerald": return [.emerald]
        case "fireRed": return [.fireRed]
        case "leafGreen": return [.leafGreen]
        case "diamond": return [.diamond]
        case "pearl": return [.pearl]
        case "platinum": return [.platinum]
        case "heartGold": return [.heartGold]
        case "soulSilver": return [.soulSilver]
        case "black": return [.black]
        case "white": return [.white]
        case "black2": return [.black2]
        case "white2": return [.white2]
        case "x": return [.x]
        case "y": return [.y]
        case "xy": return [.x, .y]
        case "omegaRuby": return [.omegaRuby]
        case "alphaSapphire": return [.alphaSapphire]
        case "oras": return [.omegaRuby, .alphaSapphire]
        case "sun": return [.sun]
        case "moon": return [.moon]
        case "ultraSun": return [.ultraSun]
        case "ultraMoon": return [.ultraMoon]
        case "letsGoPikachu": return [.letsGoPikachu]
        case "letsGoEevee": return [.letsGoEevee]
        case "sword": return [.sword]
        case "shield": return [.shield]
        case "scarlet": return [.scarlet]
        case "violet": return [.violet]
        default: return nil
        }
    }
}
