import CoreData
import Foundation
import PokedexCore
import SQLiteData

/// Values written to `typed-reads.json` by the offline catalog qualification.
public struct NativeCatalogReadback: Codable, Equatable, Sendable {
    public typealias PokemonRow = PokemonReferenceQueries.PokemonRow
    public typealias Stats = PokemonReferenceQueries.Stats
    public typealias Form = PokemonReferenceQueries.Form
    public typealias Member = PokemonReferenceQueries.Member

    public let doduo: [PokemonRow]
    public let rotom: [Form]
    public let neutralizingGas: [Member]
    public let doduoForms: [Form]
    public let scarletRoleMembers: [String: [Member]]
    public let swordForecast: [Member]
}

/// Runs fixed typed queries and compares their ordered values with the legacy catalog.
public enum NativeCatalogQualification {
    private static let doduoRoles = [
        "primary": "Run Away",
        "secondary": "Early Bird",
        "hidden": "Tangled Feet",
    ]

    public static func qualify(reader: any DatabaseReader, legacyURL: URL) throws -> NativeCatalogReadback {
        let actual = try readback(reader: reader)
        guard let url = Bundle.pokedexCore.url(forResource: "Pokedex", withExtension: "momd"),
              let model = NSManagedObjectModel(contentsOf: url) else {
            throw NativeCatalogError.validation("Could not load Pokedex model for typed qualification")
        }
        let coordinator = NSPersistentStoreCoordinator(managedObjectModel: model)
        let store = try coordinator.addPersistentStore(
            ofType: NSSQLiteStoreType,
            configurationName: nil,
            at: legacyURL,
            options: [NSReadOnlyPersistentStoreOption: true]
        )
        defer { try? coordinator.remove(store) }
        let context = NSManagedObjectContext(concurrencyType: .privateQueueConcurrencyType)
        context.persistentStoreCoordinator = coordinator
        let expected = try context.performAndWait { try legacyValues(context) }
        guard actual.doduo == expected.doduo else { throw NativeCatalogError.validation("Doduo list differs from legacy") }
        guard actual.rotom == expected.rotom else { throw NativeCatalogError.validation("Rotom forms differ from legacy") }
        guard actual.neutralizingGas == expected.neutralizingGas else {
            throw NativeCatalogError.validation("Neutralizing Gas membership differs from legacy")
        }
        guard actual.doduoForms == expected.doduoForms else {
            throw NativeCatalogError.validation("Doduo form roles or stats differ from legacy")
        }
        guard actual.scarletRoleMembers == expected.scarletRoleMembers else {
            throw NativeCatalogError.validation("Scarlet ability membership differs from legacy")
        }
        guard actual.swordForecast == expected.swordForecast else {
            throw NativeCatalogError.validation("Sword Forecast membership differs from legacy")
        }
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
        func stats(_ value: StoredStats) -> NativeCatalogReadback.Stats {
            .init(
                hp: value.hp,
                attack: value.attack,
                defense: value.defense,
                specialAttack: value.specialAttack,
                specialDefense: value.specialDefense,
                speed: value.speed
            )
        }
        func forms(_ name: String) throws -> [NativeCatalogReadback.Form] {
            try context.fetch(StoredPokemon.fetchRequest(forName: name, game: .scarlet)).flatMap(\.forms).map { form in
                let roles = [
                    "primary": form.primaryAbility?.name,
                    "secondary": form.secondaryAbility?.name,
                    "hidden": form.hiddenAbility?.name,
                ].compactMapValues { $0 }
                return .init(
                    ordinal: form.formIndex,
                    name: form.name,
                    base: stats(form.baseStats),
                    ev: stats(form.evYield),
                    slots: roles
                )
            }
        }
        let list = PokemonFilter(game: .scarlet, pokedex: .blueberry, query: .contains("Doduo"))
        let doduo = try context.fetch(list.makeFetchRequest()).map { record in
            let pokemon = Pokemon(result: record)
            return NativeCatalogReadback.PokemonRow(
                game: pokemon.game.rawValue,
                speciesIndex: pokemon.index,
                name: pokemon.name,
                generation: pokemon.generationIntroduced.rawValue,
                primaryType: pokemon.primaryType.rawValue,
                secondaryType: pokemon.secondaryType?.rawValue,
                sprite: pokemon.spriteName,
                numbers: numbers(record.pokedexNumbers)
            )
        }
        func members(_ game: Game, _ name: String) throws -> [NativeCatalogReadback.Member] {
            let filter = AbilityFilter(game: game, query: .exact(name))
            let abilities = try context.fetch(filter.makeFetchRequest())
            guard abilities.count == 1, let ability = abilities.first else {
                throw NativeCatalogError.validation("Expected exactly one legacy \(name) ability for \(game.rawValue)")
            }
            let membership = AbilityPokemonFormFilter(ability: Ability(result: ability), game: game)
            return try context.fetch(membership.makeFetchRequest()).map { form in
                let value = AbilityPokemonForm(result: form)
                return NativeCatalogReadback.Member(
                    game: value.game.rawValue,
                    speciesIndex: form.pokemonIndex,
                    ordinal: form.formIndex,
                    pokemonName: value.pokemonName,
                    formName: value.name,
                    primaryType: value.primaryType.rawValue,
                    secondaryType: value.secondaryType?.rawValue,
                    sprite: value.spriteName,
                    numbers: numbers(form.pokemon.pokedexNumbers)
                )
            }
        }
        return NativeCatalogReadback(
            doduo: doduo,
            rotom: try forms("Rotom"),
            neutralizingGas: try members(.sword, "Neutralizing Gas"),
            doduoForms: try forms("Doduo"),
            scarletRoleMembers: try doduoRoles.mapValues { try members(.scarlet, $0) },
            swordForecast: try members(.sword, "Forecast")
        )
    }

    private static func readback(reader: any DatabaseReader) throws -> NativeCatalogReadback {
        let queries = PokemonReferenceQueries(reader: reader)
        let report = NativeCatalogReadback(
            doduo: try queries.list(game: Game.scarlet.rawValue, dex: "blueberry", search: "Doduo"),
            rotom: try queries.forms(game: Game.scarlet.rawValue, name: "Rotom"),
            neutralizingGas: try queries.members(
                game: Game.sword.rawValue,
                ability: queries.ability(named: "Neutralizing Gas")
            ),
            doduoForms: try queries.forms(game: Game.scarlet.rawValue, name: "Doduo"),
            scarletRoleMembers: try doduoRoles.mapValues {
                try queries.members(game: Game.scarlet.rawValue, ability: queries.ability(named: $0))
            },
            swordForecast: try queries.members(
                game: Game.sword.rawValue,
                ability: queries.ability(named: "Forecast")
            )
        )
        guard report.doduo.count == 1, report.doduo.first?.name == "Doduo",
              report.doduo.first?.numbers["national"] == 84, report.doduo.first?.numbers["blueberry"] == 1,
              report.rotom.map(\.name) == ["Rotom", "Heat Rotom", "Wash Rotom", "Frost Rotom", "Fan Rotom", "Mow Rotom"],
              report.rotom.map(\.ordinal) == Array(0..<6),
              report.neutralizingGas.map(\.formName) == ["Koffing", "Weezing", "Galarian Weezing"],
              report.neutralizingGas.map(\.speciesIndex) == [109, 110, 110],
              report.neutralizingGas.map(\.ordinal) == [0, 0, 1],
              report.doduoForms.count == 1, report.doduoForms.first?.slots == doduoRoles,
              report.swordForecast.isEmpty,
              report.scarletRoleMembers.values.allSatisfy({ rows in
                  rows.filter { $0.speciesIndex == 84 && $0.ordinal == 0 && $0.formName == "Doduo" }.count == 1
              }) else {
            throw NativeCatalogError.validation("Native reference query fixture differs from reviewed catalog values")
        }
        return report
    }
}
