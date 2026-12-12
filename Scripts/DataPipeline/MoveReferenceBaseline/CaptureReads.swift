import CoreData
import Foundation
import PokedexCore

// Build this standalone tool against the retained macOS PokedexCore framework.
// Pass a private copy of the closed legacy store and a new JSON output path.
typealias Row = [String: Any]
typealias Workloads = [String: [Row]]

struct CaptureError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

func only<T>(_ rows: [T], _ description: String) throws -> T {
    guard rows.count == 1 else {
        throw CaptureError("Expected one \(description), found \(rows.count)")
    }
    return rows[0]
}

func moveKey(_ move: StoredMove) -> Row {
    ["game": move.game.rawValue, "moveIndex": move.index, "name": move.name]
}

func formKey(_ form: StoredPokemonForm) -> Row {
    ["game": form.game.rawValue, "speciesIndex": form.pokemon.index,
     "ordinal": form.formIndex, "formName": form.name]
}

func speciesKey(_ species: StoredPokemon) -> Row {
    ["game": species.game.rawValue, "speciesIndex": species.index, "name": species.name]
}

func machineRow(_ machine: StoredMachine) -> Row {
    ["game": machine.game.rawValue, "kind": machine.type.rawValue,
     "number": machine.number, "move": moveKey(machine.move)]
}

func entryRow(_ entry: StoredLearnsetEntry) -> Row {
    var row: Row = ["game": entry.game.rawValue, "form": formKey(entry.form),
                    "method": entry.learnsetType.rawValue, "level": entry.level,
                    "move": moveKey(entry.move)]
    row["machine"] = entry.machine.map(machineRow)
    return row
}

func breedingRow(_ entry: StoredLearnsetEntry) throws -> Row {
    let fathers = entry.fathers.sorted { $0.name < $1.name }
    let displayed = LearnsetEntry(result: entry).detailText
    guard displayed == fathers.map(\.name).joined(separator: ", ") else {
        throw CaptureError("Father order differs from the displayed order for \(entry.move.name)")
    }
    var row = entryRow(entry)
    row["fathers"] = fathers.map(speciesKey)
    return row
}

func moveDetail(_ stored: StoredMove) -> Row {
    let move = Move(result: stored)
    var row = moveKey(stored)
    row["canonicalName"] = stored.canonicalName
    row["type"] = move.type.rawValue
    row["category"] = move.category.rawValue
    row["generation"] = move.generationIntroduced.rawValue
    row["accuracy"] = move.accuracy as Any
    row["power"] = move.power as Any
    row["pp"] = move.pp as Any
    row["maxPP"] = move.maxPP as Any
    row["priority"] = move.priority
    row["moveDescription"] = move.moveDescription
    row["targetDescription"] = move.targetDescription
    row["targetSelf"] = move.targetSelf
    row["targetAlly1"] = move.targetAlly1
    row["targetAlly2"] = move.targetAlly2
    row["targetEnemy1"] = move.targetEnemy1
    row["targetEnemy2"] = move.targetEnemy2
    row["targetEnemy3"] = move.targetEnemy3
    row["bulbapediaURL"] = move.bulbapediaURL.absoluteString
    row["pokemonDBURL"] = move.pokemonDBURL.absoluteString
    return row
}

func evolutionRow(_ evolution: StoredEvolution) throws -> Row {
    func condition(_ name: String?, _ data: String?) throws -> Any {
        switch (name, data) {
        case let (name?, data?): return ["name": name, "data": data]
        case (nil, nil): return NSNull()
        default: throw CaptureError("Incomplete condition for \(evolution.familyName)")
        }
    }

    let method = evolution.method
    let payload = method.stringsForPersistence
    var row: Row = [
        "game": evolution.game.rawValue, "family": evolution.familyName,
        "from": formKey(evolution.from), "to": formKey(evolution.to),
        "method": ["name": payload.name, "data": payload.data],
        "condition": try condition(evolution.z_conditionName, evolution.z_conditionData),
        "condition2": try condition(evolution.z_conditionName2, evolution.z_conditionData2)
    ]
    row["move"] = method.move.map(moveKey)
    row["item"] = method.item.map { ["game": $0.game.rawValue, "name": $0.name] }
    row["pokemon"] = method.pokemon.map(speciesKey)
    row["ability"] = evolution.ability?.name
    return row
}

/// The framework sorts family members by the two endpoints. Within an endpoint
/// pair, Goomy's rain and fog alternatives can arrive in either order from the set.
func family(_ form: StoredPokemonForm) throws -> [Row] {
    let ordered = form.evolutions ?? []
    var rows: [Row] = []
    var start = ordered.startIndex
    while start < ordered.endIndex {
        let first = ordered[start]
        let end = ordered[start...].firstIndex { $0.from != first.from || $0.to != first.to }
            ?? ordered.endIndex
        let alternatives = ordered[start..<end].sorted {
            func payload(_ value: StoredEvolution) -> [String] {
                [value.z_methodName, value.z_methodData, value.z_conditionName, value.z_conditionData,
                 value.z_conditionName2, value.z_conditionData2].map { $0 ?? "" }
            }
            return payload($0).lexicographicallyPrecedes(payload($1))
        }
        rows.append(contentsOf: try alternatives.map(evolutionRow))
        start = end
    }
    return rows
}

func capture(_ context: NSManagedObjectContext) throws -> Workloads {
    func form(_ name: String, _ game: Game) throws -> StoredPokemonForm {
        let species = try only(context.fetch(StoredPokemon.fetchRequest(forName: name, game: game)), "\(game) \(name)")
        return try only(species.forms.filter { $0.formIndex == 0 && $0.name == name }, "\(name) default form")
    }

    func moves(_ name: String, _ index: Int, _ game: Game) throws -> [StoredMove] {
        let request = StoredMove.fetchRequest(withName: name, game: game)
        request.fetchLimit = 0
        request.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: [
            request.predicate!, NSPredicate(format: "z_index == %d", index)
        ])
        return try context.fetch(request)
    }

    func machines(_ name: String, _ index: Int, _ game: Game) throws -> [Row] {
        let request = MachineFilter(game: game).makeFetchRequest()
        request.predicate = NSCompoundPredicate(andPredicateWithSubpredicates: [
            request.predicate!, NSPredicate(format: "z_move.z_index == %d AND z_move.z_name == %@", index, name)
        ])
        request.sortDescriptors = [NSSortDescriptor(key: "z_type", ascending: true),
                                   NSSortDescriptor(key: "z_number", ascending: true)]
        return try context.fetch(request).map(machineRow)
    }

    func entries(_ filter: LearnsetEntryFilter, named name: String? = nil) throws -> [StoredLearnsetEntry] {
        var filter = filter
        if let name { filter.query = .exact(name) }
        return try context.fetch(filter.makeFetchRequest())
    }

    let pikachu = try form("Pikachu", .fireRed)
    let fireRed = PokemonDetailForm(result: pikachu)
    let sword = try PokemonDetailForm(result: form("Pikachu", .sword))
    let turtwig = try PokemonDetailForm(result: form("Turtwig", .national))
    let mrRime = try PokemonDetailForm(result: form("Mr. Rime", .national))

    let iceBeam = try moves("Ice Beam", 406, .national)
    let wish = try moves("Wish", 920, .sword)
    let thunderShock = try moves("Thunder Shock", 858, .fireRed)
    let softBoiled = try moves("Soft-Boiled", 755, .fireRed)
    let iceBeamMove = try Move(result: only(iceBeam, "National Ice Beam"))
    let wishMove = try Move(result: only(wish, "Sword Wish"))

    var results = Workloads()
    results["nationalIceBeamDetail"] = iceBeam.map(moveDetail)
    results["swordWishDetail"] = wish.map(moveDetail)
    results["redThunderShockDetail"] = try moves("Thunder Shock", 858, .red).map(moveDetail)
    results["fireRedThunderShockDetail"] = thunderShock.map(moveDetail)
    results["redWishDetail"] = try moves("Wish", 920, .red).map(moveDetail)
    results["nationalIceBeamWrongIndexDetail"] = try moves("Ice Beam", 68, .national).map(moveDetail)
    results["nationalIceBeamMachines"] = try machines("Ice Beam", 406, .national)
    results["swordIceBeamMachines"] = try machines("Ice Beam", 406, .sword)
    results["nationalSurfMachines"] = try machines("Surf", 816, .national)
    results["legendsArceusIceBeamMachines"] = try machines("Ice Beam", 406, .legendsArceus)
    results["swordWishMachines"] = try machines("Wish", 920, .sword)

    results["fireRedPikachuLevel"] = try entries(.level(pokemonForm: fireRed)).map(entryRow)
    results["fireRedPikachuLevelAtMost11"] = try entries(.level(pokemonForm: fireRed, maxLevel: 11)).map(entryRow)
    results["fireRedPikachuLevelAtMost0"] = try entries(.level(pokemonForm: fireRed, maxLevel: 0)).map(entryRow)
    results["fireRedPikachuMachine"] = try entries(.machine(pokemonForm: fireRed)).map(entryRow)
    results["fireRedPikachuBreeding"] = try entries(.breeding(pokemonForm: fireRed)).map(entryRow)
    results["fireRedPikachuTutoring"] = try entries(.tutoring(pokemonForm: fireRed)).map(entryRow)
    results["nationalMrRimeIceBeamMachine"] = try entries(.machine(pokemonForm: mrRime), named: "Ice Beam").map(entryRow)
    results["swordPikachuWishFathers"] = try entries(.breeding(pokemonForm: sword), named: "Wish").map(breedingRow)
    results["nationalTurtwigEarthPowerFathers"] = try entries(.breeding(pokemonForm: turtwig), named: "Earth Power").map(breedingRow)
    results["swordPikachuRecoverFathers"] = try entries(.breeding(pokemonForm: sword), named: "Recover").map(breedingRow)

    // The original reverse-machine filter selects the entry and form by game,
    // then follows machine.move to match the index even for a source-game machine.
    results["nationalIceBeamMachineLearners"] = try entries(.machine(move: iceBeamMove)).map(entryRow)
    results["swordWishMachineLearners"] = try entries(.machine(move: wishMove)).map(entryRow)
    results["swordWishBreedingLearners"] = try entries(.breeding(move: wishMove)).map(entryRow)
    let levelMove = try Move(result: only(thunderShock, "FireRed Thunder Shock"))
    let tutorMove = try Move(result: only(softBoiled, "FireRed Soft-Boiled"))
    results["fireRedThunderShockLevelLearners"] = try entries(.level(move: levelMove)).map(entryRow)
    results["fireRedSoftBoiledTutoringLearners"] = try entries(.tutoring(move: tutorMove)).map(entryRow)

    results["nationalAipomFamily"] = try family(form("Aipom", .national))
    results["nationalAmbipomFamily"] = try family(form("Ambipom", .national))
    results["nationalGoomyFamily"] = try family(form("Goomy", .national))
    results["legendsArceusGoomyFamily"] = try family(form("Goomy", .legendsArceus))
    results["fireRedPikachuFamily"] = try family(pikachu)
    results["fireRedDittoFamily"] = try family(form("Ditto", .fireRed))
    return results
}

/// Keep fetch order visible in diffs by writing one result row per line.
func write(_ workloads: Workloads, to url: URL) throws {
    func json(_ object: Any) throws -> String {
        let bytes = try JSONSerialization.data(withJSONObject: object, options: [.sortedKeys, .withoutEscapingSlashes, .fragmentsAllowed])
        return String(decoding: bytes, as: UTF8.self)
    }
    let fields = try workloads.keys.sorted().map { name in
        let key = try json(name)
        let rows = try workloads[name]!.map { try "    " + json($0) }
        if rows.isEmpty { return "  \(key): []" }
        return "  \(key): [\n" + rows.joined(separator: ",\n") + "\n  ]"
    }
    try Data(("{\n" + fields.joined(separator: ",\n") + "\n}\n").utf8).write(to: url, options: .withoutOverwriting)
}

guard CommandLine.arguments.count == 3 else {
    throw CaptureError("Usage: CaptureReads PRIVATE_STORE.sqlite NEW_OUTPUT.json")
}
let framework = Bundle(for: StoredMove.self)
guard let modelURL = framework.url(forResource: "Pokedex", withExtension: "momd"),
      let model = NSManagedObjectModel(contentsOf: modelURL) else {
    throw CaptureError("Missing Pokedex model in \(framework.bundlePath)")
}
print("Loaded framework:", framework.executablePath ?? framework.bundlePath)
print("Loaded model:", modelURL.path)
let coordinator = NSPersistentStoreCoordinator(managedObjectModel: model)
let store = try coordinator.addPersistentStore(ofType: NSSQLiteStoreType, configurationName: nil,
    at: URL(fileURLWithPath: CommandLine.arguments[1]), options: [NSReadOnlyPersistentStoreOption: true])
let context = NSManagedObjectContext(concurrencyType: .mainQueueConcurrencyType)
context.persistentStoreCoordinator = coordinator
let workloads = try capture(context)
try coordinator.remove(store)
try write(workloads, to: URL(fileURLWithPath: CommandLine.arguments[2]))
