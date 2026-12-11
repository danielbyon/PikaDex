import CoreData
import Foundation
import PokedexCore
import SQLiteData

/// Materialized catalog values used to compare the native and Core Data readers.
/// A missing dex entry denotes the legacy -1 sentinel. Zero remains a member.
public struct NativeCatalogReadback: Codable, Equatable, Sendable {
    public struct PokemonRow: Codable, Equatable, Sendable {
        public let game: String
        public let speciesIndex: Int
        public let name: String
        public let generation: Int
        public let primaryType: String
        public let secondaryType: String?
        public let sprite: String
        public let numbers: [String: Int]
    }

    public struct Stats: Codable, Equatable, Sendable {
        public let hp, attack, defense, specialAttack, specialDefense, speed: Int
    }

    public struct Form: Codable, Equatable, Sendable {
        public let ordinal: Int
        public let name: String
        public let base: Stats
        public let ev: Stats
        public let slots: [String: String]
    }

    public struct Member: Codable, Equatable, Sendable {
        public let game: String
        public let speciesIndex, ordinal: Int
        public let pokemonName, formName, primaryType: String
        public let secondaryType: String?
        public let sprite: String
        public let numbers: [String: Int]
    }

    public let doduo: [PokemonRow]
    public let rotom: [Form]
    public let neutralizingGas: [Member]
    public let doduoForms: [Form]
    public let scarletRoleMembers: [String: [Member]]
    public let swordForecast: [Member]
}

/// Reads from the caller's catalog connection. Each operation materializes its
/// values inside one read transaction, including optional roles and dex numbers.
public struct PokemonReferenceQueries {
    fileprivate static let doduoRoles = ["primary": "Run Away", "secondary": "Early Bird", "hidden": "Tangled Feet"]
    private let reader: any DatabaseReader

    public init(reader: any DatabaseReader) {
        self.reader = reader
    }

    public func list(game: String, dex: String, search: String) throws -> [NativeCatalogReadback.PokemonRow] {
        let canonical = search.normalizedForSearch
        return try reader.read { db in
            let rows = try NativePokemon.join(NativePokedexNumber.all) { $0.id.eq($1.pokemonID) }
                .where { pokemon, number in
                    pokemon.dataset.eq(game) && number.dexKind.eq(dex) && pokemon.canonicalName.instr(canonical).gt(0)
                }
                .order { $1.number }.fetchAll(db)
            return try rows.map { pokemon, _ in
                try .init(game: pokemon.dataset, speciesIndex: pokemon.speciesIndex, name: pokemon.name,
                          generation: pokemon.generationIntroduced, primaryType: pokemon.overallPrimaryType,
                          secondaryType: pokemon.overallSecondaryType, sprite: pokemon.spriteName,
                          numbers: Self.numbers(db, pokemonID: pokemon.id))
            }
        }
    }

    public func forms(game: String, name: String) throws -> [NativeCatalogReadback.Form] {
        try reader.read { db in
            let rows = try NativePokemonForm.join(NativePokemon.all) { $0.pokemonID.eq($1.id) }
                .where { _, pokemon in pokemon.dataset.eq(game) && pokemon.name.eq(name) }
                .order { form, _ in form.ordinal }.fetchAll(db)
            return try rows.map { form, _ in
                let stats = try NativeFormStats.where { $0.formID.eq(form.id) }.fetchAll(db)
                func block(_ role: String) throws -> NativeCatalogReadback.Stats {
                    guard let row = stats.first(where: { $0.role == role }) else {
                        throw PipelineError.validation("Missing \(role) for \(game)/\(name)/\(form.ordinal)")
                    }
                    return .init(hp: row.hp, attack: row.attack, defense: row.defense,
                                 specialAttack: row.specialAttack, specialDefense: row.specialDefense, speed: row.speed)
                }
                let slots = try NativeFormAbility.where { $0.formID.eq(form.id) }.fetchAll(db)
                return try .init(ordinal: form.ordinal, name: form.name, base: block("baseStats"), ev: block("evYield"),
                                 slots: Dictionary(uniqueKeysWithValues: slots.map { ($0.role, $0.abilityName) }))
            }
        }
    }

    public func ability(named name: String) throws -> String {
        try reader.read { db in
            guard let ability = try NativeAbility.where({ $0.name.eq(name) }).fetchOne(db) else {
                throw PipelineError.validation("Missing native ability \(name)")
            }
            return ability.name
        }
    }

    public func members(game: String, ability: String) throws -> [NativeCatalogReadback.Member] {
        try reader.read { db in
            let matching = NativeFormAbility.where { $0.abilityName.eq(ability) }.select(\.formID)
            let rows = try NativePokemonForm.where { $0.id.in(matching) }
                .join(NativePokemon.all) { $0.pokemonID.eq($1.id) }
                .where { _, pokemon in pokemon.dataset.eq(game) }
                .order { form, pokemon in (pokemon.speciesIndex, form.ordinal) }.fetchAll(db)
            return try rows.map { form, pokemon in
                try .init(game: pokemon.dataset, speciesIndex: pokemon.speciesIndex, ordinal: form.ordinal,
                          pokemonName: pokemon.name, formName: form.name, primaryType: form.primaryType,
                          secondaryType: form.secondaryType,
                          sprite: PokemonImageNameFormatter.menuSpriteName(forPokemonName: pokemon.name, formName: form.name,
                                                                           index: pokemon.speciesIndex),
                          numbers: Self.numbers(db, pokemonID: pokemon.id))
            }
        }
    }

    private static func numbers(_ db: Database, pokemonID: Int) throws -> [String: Int] {
        let rows = try NativePokedexNumber.where { $0.pokemonID.eq(pokemonID) }.fetchAll(db)
        return Dictionary(uniqueKeysWithValues: rows.map { ($0.dexKind, $0.number) })
    }

    /// Runs the production legacy filters against the accepted catalog. Qualification
    /// fails if either reader drops a value, changes role, or reorders a result.
    public static func qualify(reader: any DatabaseReader, legacyURL: URL) throws -> NativeCatalogReadback {
        let actual = try NativeCatalogReader.readback(reader: reader)
        guard let url = Bundle.pokedexCore.url(forResource: "Pokedex", withExtension: "momd"),
              let model = NSManagedObjectModel(contentsOf: url) else {
            throw PipelineError.validation("Could not load Pokedex model for typed qualification")
        }
        let coordinator = NSPersistentStoreCoordinator(managedObjectModel: model)
        let store = try coordinator.addPersistentStore(ofType: NSSQLiteStoreType, configurationName: nil, at: legacyURL,
                                                        options: [NSReadOnlyPersistentStoreOption: true])
        defer { try? coordinator.remove(store) }
        let context = NSManagedObjectContext(concurrencyType: .privateQueueConcurrencyType)
        context.persistentStoreCoordinator = coordinator
        let expected = try context.performAndWait { try legacyValues(context) }
        guard actual.doduo == expected.doduo else { throw PipelineError.validation("Doduo list differs from legacy") }
        guard actual.rotom == expected.rotom else { throw PipelineError.validation("Rotom forms differ from legacy") }
        guard actual.neutralizingGas == expected.neutralizingGas else { throw PipelineError.validation("Neutralizing Gas membership differs from legacy") }
        guard actual.doduoForms == expected.doduoForms else { throw PipelineError.validation("Doduo form roles or stats differ from legacy") }
        guard actual.scarletRoleMembers == expected.scarletRoleMembers else { throw PipelineError.validation("Scarlet ability membership differs from legacy") }
        guard actual.swordForecast == expected.swordForecast else { throw PipelineError.validation("Sword Forecast membership differs from legacy") }
        return actual
    }

    private static func legacyValues(_ context: NSManagedObjectContext) throws -> NativeCatalogReadback {
        func numbers(_ record: StoredPokedexNumbers) -> [String: Int] {
            var values: [String: Int] = [:]
            for key in record.entity.attributesByName.keys where key.hasPrefix("z_") {
                if let value = record.value(forKey: key) as? NSNumber, value.intValue != -1 {
                    values[String(key.dropFirst(2))] = value.intValue
                }
            }
            return values
        }
        func stats(_ v: StoredStats) -> NativeCatalogReadback.Stats {
            .init(hp: v.hp, attack: v.attack, defense: v.defense, specialAttack: v.specialAttack,
                  specialDefense: v.specialDefense, speed: v.speed)
        }
        func forms(_ name: String) throws -> [NativeCatalogReadback.Form] {
            try context.fetch(StoredPokemon.fetchRequest(forName: name, game: .scarlet)).flatMap(\.forms).map { form in
                let roles = ["primary": form.primaryAbility?.name, "secondary": form.secondaryAbility?.name,
                             "hidden": form.hiddenAbility?.name].compactMapValues { $0 }
                return .init(ordinal: form.formIndex, name: form.name, base: stats(form.baseStats),
                             ev: stats(form.evYield), slots: roles)
            }
        }
        let list = PokemonFilter(game: .scarlet, pokedex: .blueberry, query: .contains("Doduo"))
        let doduo = try context.fetch(list.makeFetchRequest()).map { record in
            let p = Pokemon(result: record)
            return NativeCatalogReadback.PokemonRow(game: p.game.rawValue, speciesIndex: p.index, name: p.name,
                generation: p.generationIntroduced.rawValue, primaryType: p.primaryType.rawValue,
                secondaryType: p.secondaryType?.rawValue, sprite: p.spriteName, numbers: numbers(record.pokedexNumbers))
        }
        func members(_ game: Game, _ name: String) throws -> [NativeCatalogReadback.Member] {
            let filter = AbilityFilter(game: game, query: .exact(name))
            let abilities = try context.fetch(filter.makeFetchRequest())
            guard abilities.count == 1, let ability = abilities.first else {
                throw PipelineError.validation("Expected exactly one legacy \(name) ability for \(game.rawValue)")
            }
            let membership = AbilityPokemonFormFilter(ability: Ability(result: ability), game: game)
            return try context.fetch(membership.makeFetchRequest()).map { form in
                let value = AbilityPokemonForm(result: form)
                return NativeCatalogReadback.Member(game: value.game.rawValue, speciesIndex: form.pokemonIndex, ordinal: form.formIndex,
                    pokemonName: value.pokemonName, formName: value.name, primaryType: value.primaryType.rawValue,
                    secondaryType: value.secondaryType?.rawValue, sprite: value.spriteName, numbers: numbers(form.pokemon.pokedexNumbers))
            }
        }
        return try .init(doduo: doduo, rotom: forms("Rotom"), neutralizingGas: members(.sword, "Neutralizing Gas"),
                         doduoForms: forms("Doduo"), scarletRoleMembers: doduoRoles.mapValues { try members(.scarlet, $0) },
                         swordForecast: members(.sword, "Forecast"))
    }
}

extension NativeCatalogReader {
    public static func readback(reader: any DatabaseReader) throws -> NativeCatalogReadback {
        let q = PokemonReferenceQueries(reader: reader)
        let report = try NativeCatalogReadback(
            doduo: q.list(game: Game.scarlet.rawValue, dex: "blueberry", search: "Doduo"),
            rotom: q.forms(game: Game.scarlet.rawValue, name: "Rotom"),
            neutralizingGas: q.members(game: Game.sword.rawValue, ability: q.ability(named: "Neutralizing Gas")),
            doduoForms: q.forms(game: Game.scarlet.rawValue, name: "Doduo"),
            scarletRoleMembers: PokemonReferenceQueries.doduoRoles.mapValues {
                try q.members(game: Game.scarlet.rawValue, ability: q.ability(named: $0))
            },
            swordForecast: q.members(game: Game.sword.rawValue, ability: q.ability(named: "Forecast")))
        guard report.doduo.count == 1, report.doduo.first?.name == "Doduo",
              report.doduo.first?.numbers["national"] == 84, report.doduo.first?.numbers["blueberry"] == 1,
              report.rotom.map(\.name) == ["Rotom", "Heat Rotom", "Wash Rotom", "Frost Rotom", "Fan Rotom", "Mow Rotom"],
              report.rotom.map(\.ordinal) == Array(0..<6),
              report.neutralizingGas.map(\.formName) == ["Koffing", "Weezing", "Galarian Weezing"],
              report.neutralizingGas.map(\.speciesIndex) == [109, 110, 110], report.neutralizingGas.map(\.ordinal) == [0, 0, 1],
              report.doduoForms.count == 1, report.doduoForms.first?.slots == PokemonReferenceQueries.doduoRoles,
              report.swordForecast.isEmpty,
              report.scarletRoleMembers.values.allSatisfy({ rows in
                  rows.filter { $0.speciesIndex == 84 && $0.ordinal == 0 && $0.formName == "Doduo" }.count == 1
              }) else {
            throw PipelineError.validation("Native reference query fixture differs from reviewed catalog values")
        }
        return report
    }
}
