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

/// Ordered query results and related IDs checked against the generated Core Data catalog.
public struct NativeCatalogCoexistenceReadback: Codable, Equatable, Sendable {
    public let game: String
    public let locations: [NativeLocation]
    public let mapLocation: NativeLocation
    public let maps: [NativeLocationMap]
    public let encounterLocation: NativeLocation
    public let encountersAtLocation: [NativeLocationPokemon]
    public let encountersForPokemonName: String
    public let encountersForPokemon: [NativeLocationPokemon]
    public let items: [NativeCatalogItem]
    public let bagItem: NativeCatalogItem
    public let bagDetails: NativeBagItemInfo
    public let bagDetailsForBerryItem: NativeBagItemInfo?
    public let berryItem: NativeCatalogItem
    public let berryDetails: NativeBerryItemInfo
    public let berryDetailsForBagItem: NativeBerryItemInfo?

    private enum CodingKeys: String, CodingKey {
        case game
        case locations
        case mapLocation
        case maps
        case encounterLocation
        case encountersAtLocation
        case encountersForPokemonName
        case encountersForPokemon
        case items
        case bagItem
        case bagDetails
        case bagDetailsForBerryItem
        case berryItem
        case berryDetails
        case berryDetailsForBagItem
    }

    public func encode(to encoder: Encoder) throws {
        var container = encoder.container(keyedBy: CodingKeys.self)
        try container.encode(game, forKey: .game)
        try container.encode(locations, forKey: .locations)
        try container.encode(mapLocation, forKey: .mapLocation)
        try container.encode(maps, forKey: .maps)
        try container.encode(encounterLocation, forKey: .encounterLocation)
        try container.encode(encountersAtLocation, forKey: .encountersAtLocation)
        try container.encode(encountersForPokemonName, forKey: .encountersForPokemonName)
        try container.encode(encountersForPokemon, forKey: .encountersForPokemon)
        try container.encode(items, forKey: .items)
        try container.encode(bagItem, forKey: .bagItem)
        try container.encode(bagDetails, forKey: .bagDetails)
        try container.encode(bagDetailsForBerryItem, forKey: .bagDetailsForBerryItem)
        try container.encode(berryItem, forKey: .berryItem)
        try container.encode(berryDetails, forKey: .berryDetails)
        try container.encode(berryDetailsForBagItem, forKey: .berryDetailsForBagItem)
    }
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

    /// Compares location, encounter, item, and optional-detail queries with legacy Core Data values.
    public static func qualifyCoexistence(
        reader: any DatabaseReader,
        legacyURL: URL
    ) throws -> NativeCatalogCoexistenceReadback {
        guard let url = Bundle.pokedexCore.url(forResource: "Pokedex", withExtension: "momd"),
              let model = NSManagedObjectModel(contentsOf: url) else {
            throw NativeCatalogError.validation("Could not load Pokedex model for coexistence qualification")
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
        return try context.performAndWait {
            try coexistenceValues(reader: reader, context: context)
        }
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

    private static func coexistenceValues(
        reader: any DatabaseReader,
        context: NSManagedObjectContext
    ) throws -> NativeCatalogCoexistenceReadback {
        let game = Game.moon
        let queries = NativeCatalogQueries(reader: reader)
        let nativeLocations = try queries.locations(for: game)
        let legacyLocations = try context.fetch(LocationFilter(game: game).makeFetchRequest())
        guard !nativeLocations.isEmpty else {
            throw NativeCatalogError.validation("Native location query returned no rows for \(game.rawValue)")
        }
        let nativeLocationValues = nativeLocations.map(LocationValues.init)
        let legacyLocationValues = legacyLocations.map(LocationValues.init)
        guard nativeLocationValues.count == legacyLocationValues.count else {
            throw NativeCatalogError.validation(
                "Native location count differs from the generated legacy catalog: " +
                    "native=\(nativeLocationValues.count), legacy=\(legacyLocationValues.count)"
            )
        }
        if let mismatch = zip(nativeLocationValues, legacyLocationValues).enumerated()
            .first(where: { $0.element.0 != $0.element.1 }) {
            throw NativeCatalogError.validation(
                "Native location query differs from legacy at index \(mismatch.offset): " +
                    "native [\(mismatch.element.0)] != legacy [\(mismatch.element.1)]"
            )
        }

        guard let legacyMapLocation = legacyLocations
            .filter({ !$0.maps.isEmpty })
            .max(by: { $0.maps.count < $1.maps.count }),
              let nativeMapLocation = nativeLocations.first(where: {
                  LocationValues($0) == LocationValues(legacyMapLocation)
              }) else {
            throw NativeCatalogError.validation("No matching location with maps exists in both catalogs")
        }
        let nativeMaps = try queries.maps(for: nativeMapLocation)
        let legacyMaps = legacyMapLocation.maps
        guard nativeMaps.map({ MapValues($0, location: nativeMapLocation) }) ==
                legacyMaps.map({ MapValues($0, location: legacyMapLocation) }) else {
            throw NativeCatalogError.validation("Location maps or their order differ from the generated legacy catalog")
        }

        let encounterRequest: NSFetchRequest<StoredLocationPokemon> = StoredLocationPokemon.fetchRequest()
        encounterRequest.predicate = NSPredicate(format: "z_game == %@", game.rawValue)
        encounterRequest.relationshipKeyPathsForPrefetching = [
            #keyPath(StoredLocationPokemon.z_location),
            #keyPath(StoredLocationPokemon.z_pokemon),
        ]
        encounterRequest.sortDescriptors = [
            NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_location.z_name), ascending: true),
            NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_area), ascending: true),
            NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_captureMethod), ascending: true),
            NSSortDescriptor(key: #keyPath(StoredLocationPokemon.z_pokemon.z_name), ascending: true),
        ]
        let allLegacyEncounters = try context.fetch(encounterRequest)
        let encountersByLocation = Dictionary(grouping: allLegacyEncounters, by: { $0.z_location?.objectID })
        guard let legacyEncounterLocation = allLegacyEncounters
            .compactMap(\.z_location)
            .max(by: {
                (encountersByLocation[$0.objectID]?.count ?? 0) < (encountersByLocation[$1.objectID]?.count ?? 0)
            }),
              let nativeEncounterLocation = nativeLocations.first(where: {
                  LocationValues($0) == LocationValues(legacyEncounterLocation)
              }) else {
            throw NativeCatalogError.validation("No matching location with encounters exists in both catalogs")
        }

        let nativeLocationsByID = Dictionary(uniqueKeysWithValues: nativeLocations.map { ($0.id, $0) })
        let nativePokemon = try reader.read { db in
            try NativePokemon.where { $0.dataset.eq(game.rawValue) }.fetchAll(db)
        }
        let nativePokemonNamesByID = Dictionary(uniqueKeysWithValues: nativePokemon.map { ($0.id, $0.name) })
        let nativeAtLocation = try queries.encounters(at: nativeEncounterLocation)
        let legacyAtLocation = try context.fetch(
            StoredLocationPokemon.fetchRequest(for: legacyEncounterLocation, game: game)
        )
        let nativeEncounterValues = try nativeAtLocation.map {
            try EncounterValues($0, locations: nativeLocationsByID, pokemonNames: nativePokemonNamesByID)
        }
        let legacyEncounterValues = try legacyAtLocation.map(EncounterValues.init)
        guard encountersMatch(
            nativeEncounterValues,
            legacyEncounterValues,
            orderKey: { $0.locationOrderKey }
        ) else {
            throw NativeCatalogError.validation("Location encounters or their order differ from the generated legacy catalog")
        }

        let encountersByPokemon = Dictionary(grouping: allLegacyEncounters, by: { $0.z_pokemon?.objectID })
        guard let legacyPokemon = allLegacyEncounters
            .compactMap(\.z_pokemon)
            .max(by: {
                (encountersByPokemon[$0.objectID]?.count ?? 0) < (encountersByPokemon[$1.objectID]?.count ?? 0)
            }),
              let nativeSpecies = nativePokemon.first(where: { $0.name == legacyPokemon.name }) else {
            throw NativeCatalogError.validation("No Pokémon encounter exists in both catalogs")
        }
        let nativeForPokemon = try queries.encounters(for: nativeSpecies.id, in: game)
        let legacyForPokemon = try context.fetch(StoredLocationPokemon.fetchRequest(for: legacyPokemon, game: game))
        let nativeSpeciesEncounterValues = try nativeForPokemon.map {
            try EncounterValues($0, locations: nativeLocationsByID, pokemonNames: nativePokemonNamesByID)
        }
        let legacySpeciesEncounterValues = try legacyForPokemon.map(EncounterValues.init)
        guard encountersMatch(
            nativeSpeciesEncounterValues,
            legacySpeciesEncounterValues,
            orderKey: { $0.speciesOrderKey }
        ) else {
            throw NativeCatalogError.validation("Pokémon encounters or their order differ from the generated legacy catalog")
        }

        let nativeItems = try queries.items(for: game)
        let legacyItems = try context.fetch(ItemFilter(game: game).makeFetchRequest())
        guard !nativeItems.isEmpty, itemsMatch(nativeItems, legacyItems) else {
            throw NativeCatalogError.validation("Items or their order differ from the generated legacy catalog")
        }
        guard let legacyBagItem = legacyItems.first(where: { $0.bagInfo != nil }),
              let legacyBagInfo = legacyBagItem.bagInfo,
              let nativeBagItem = try queries.item(named: legacyBagItem.name, in: game),
              let nativeBagInfo = try queries.bagDetails(for: nativeBagItem.id),
              nativeBagInfo.itemID == nativeBagItem.id,
              BagValues(nativeBagInfo, itemName: legacyBagItem.name) == BagValues(legacyBagInfo, itemName: legacyBagItem.name),
              ItemValues(nativeBagItem) == ItemValues(legacyBagItem) else {
            throw NativeCatalogError.validation("Named item or bag details differ from the generated legacy catalog")
        }
        guard let legacyBerryItem = legacyItems.first(where: { $0.berryInfo != nil }),
              let legacyBerryInfo = legacyBerryItem.berryInfo,
              let nativeBerryItem = try queries.item(named: legacyBerryItem.name, in: game),
              let nativeBerryInfo = try queries.berryDetails(for: nativeBerryItem.id),
              nativeBerryInfo.itemID == nativeBerryItem.id,
              BerryValues(nativeBerryInfo, itemName: legacyBerryItem.name) ==
                BerryValues(legacyBerryInfo, itemName: legacyBerryItem.name),
              ItemValues(nativeBerryItem) == ItemValues(legacyBerryItem) else {
            throw NativeCatalogError.validation("Named berry or berry details differ from the generated legacy catalog")
        }

        let bagDetailsForBerryItem = try queries.bagDetails(for: nativeBerryItem.id)
        let berryDetailsForBagItem = try queries.berryDetails(for: nativeBagItem.id)
        guard BagValues(bagDetailsForBerryItem, itemName: legacyBerryItem.name) ==
                legacyBerryItem.bagInfo.map({ BagValues($0, itemName: legacyBerryItem.name) }),
              bagDetailsForBerryItem?.itemID == legacyBerryItem.bagInfo.map({ _ in nativeBerryItem.id }),
              BerryValues(berryDetailsForBagItem, itemName: legacyBagItem.name) ==
                legacyBagItem.berryInfo.map({ BerryValues($0, itemName: legacyBagItem.name) }),
              berryDetailsForBagItem?.itemID == legacyBagItem.berryInfo.map({ _ in nativeBagItem.id }) else {
            throw NativeCatalogError.validation("Optional item detail relationships differ from the generated legacy catalog")
        }

        return NativeCatalogCoexistenceReadback(
            game: game.rawValue,
            locations: nativeLocations,
            mapLocation: nativeMapLocation,
            maps: nativeMaps,
            encounterLocation: nativeEncounterLocation,
            encountersAtLocation: nativeAtLocation,
            encountersForPokemonName: legacyPokemon.name,
            encountersForPokemon: nativeForPokemon,
            items: nativeItems,
            bagItem: nativeBagItem,
            bagDetails: nativeBagInfo,
            bagDetailsForBerryItem: bagDetailsForBerryItem,
            berryItem: nativeBerryItem,
            berryDetails: nativeBerryInfo,
            berryDetailsForBagItem: berryDetailsForBagItem
        )
    }

    private struct LocationValues: Equatable, CustomStringConvertible {
        let game: String
        let region: String
        let name: String
        let canonicalName: String
        let nameIndex: Int
        let bulbapediaURL: String?
        let pokemonDBURL: String?

        var description: String {
            "game=\(game), region=\(region), name=\(name), canonicalName=\(canonicalName), " +
                "nameIndex=\(nameIndex), bulbapediaURL=\(String(describing: bulbapediaURL)), " +
                "pokemonDBURL=\(String(describing: pokemonDBURL))"
        }

        init(_ value: NativeLocation) {
            game = value.dataset
            region = value.region
            name = value.name
            canonicalName = value.canonicalName
            nameIndex = value.nameIndex
            bulbapediaURL = value.bulbapediaURL.flatMap { URL(string: $0)?.absoluteString }
            pokemonDBURL = value.pokemonDBURL.flatMap { URL(string: $0)?.absoluteString }
        }

        init(_ value: StoredLocation) {
            game = value.game.rawValue
            region = value.region.rawValue
            name = value.name
            canonicalName = value.canonicalName
            nameIndex = Int(value.i_nameIndex)
            bulbapediaURL = value.bulbapediaURL?.absoluteString
            pokemonDBURL = value.pokemonDBURL?.absoluteString
        }
    }

    private struct MapValues: Equatable {
        let game: String
        let locationName: String
        let locationRegion: String
        let areaName: String
        let filename: String

        init(_ value: NativeLocationMap, location: NativeLocation) {
            game = value.dataset
            locationName = location.name
            locationRegion = location.region
            areaName = value.areaName
            filename = value.filename
        }

        init(_ value: StoredLocationMap, location: StoredLocation) {
            game = location.game.rawValue
            locationName = location.name
            locationRegion = location.region.rawValue
            areaName = value.areaName
            filename = value.filename
        }
    }

    private struct LocationEncounterOrderKey: Hashable {
        let area: String
        let captureMethod: String
        let pokemonName: String
    }

    private struct SpeciesEncounterOrderKey: Hashable {
        let locationName: String
        let area: String
        let captureMethod: String
    }

    private struct ItemOrderKey: Hashable {
        let nameIndex: Int
        let generationIntroduced: Int
    }

    private struct EncounterValues: Hashable {
        let game: String
        let locationName: String
        let locationRegion: String
        let pokemonName: String?
        let detail: String?
        let area: String
        let captureMethod: String
        let encounterCondition: String
        let encounterRate: String
        let encounterRateType: String
        let levelLow: Int
        let levelHigh: Int?
        let timeOfDay: String?

        var locationOrderKey: LocationEncounterOrderKey {
            .init(area: area, captureMethod: captureMethod, pokemonName: pokemonName ?? "")
        }

        var speciesOrderKey: SpeciesEncounterOrderKey {
            .init(locationName: locationName, area: area, captureMethod: captureMethod)
        }

        init(
            _ value: NativeLocationPokemon,
            locations: [Int: NativeLocation],
            pokemonNames: [Int: String]
        ) throws {
            guard let location = locations[value.locationID] else {
                throw NativeCatalogError.validation("Native encounter references a missing location")
            }
            game = value.dataset
            locationName = location.name
            locationRegion = location.region
            pokemonName = try NativeCatalogQualification.resolvePokemonName(value.pokemonID, from: pokemonNames)
            detail = value.detail
            area = value.area
            captureMethod = value.captureMethod
            encounterCondition = value.encounterCondition
            encounterRate = value.encounterRate
            encounterRateType = value.encounterRateType
            levelLow = value.levelLow
            levelHigh = value.levelHigh
            timeOfDay = value.timeOfDay
        }

        init(_ value: StoredLocationPokemon) throws {
            guard let location = value.z_location else {
                throw NativeCatalogError.validation("Legacy encounter has no location relationship")
            }
            game = value.game.rawValue
            locationName = location.name
            locationRegion = location.region.rawValue
            pokemonName = value.z_pokemon?.name
            detail = value.detail
            area = value.area
            captureMethod = value.captureMethod.rawValue
            encounterCondition = value.encounterCondition
            encounterRate = value.z_encounterRate ?? ""
            encounterRateType = value.z_encounterRateType ?? ""
            levelLow = value.levelLow
            levelHigh = value.levelHigh
            timeOfDay = value.z_timeOfDay
        }
    }

    /// Checks ordered sort keys and compares rows without an order inside tied sort groups.
    private static func encountersMatch<Key: Hashable>(
        _ native: [EncounterValues],
        _ legacy: [EncounterValues],
        orderKey: (EncounterValues) -> Key
    ) -> Bool {
        orderedTieGroupsMatch(native, legacy, orderKey: orderKey)
    }

    /// Preserves the declared sort order while comparing tied rows as a multiset.
    static func orderedTieGroupsMatch<Row: Hashable, Key: Hashable>(
        _ native: [Row],
        _ legacy: [Row],
        orderKey: (Row) -> Key
    ) -> Bool {
        guard native.map(orderKey) == legacy.map(orderKey) else { return false }
        let nativeGroups = Dictionary(grouping: native, by: orderKey)
        let legacyGroups = Dictionary(grouping: legacy, by: orderKey)
        guard Set(nativeGroups.keys) == Set(legacyGroups.keys) else { return false }
        return nativeGroups.allSatisfy { key, rows in
            guard let legacyRows = legacyGroups[key], rows.count == legacyRows.count else { return false }
            let nativeCounts = Dictionary(grouping: rows, by: { $0 }).mapValues { $0.count }
            let legacyCounts = Dictionary(grouping: legacyRows, by: { $0 }).mapValues { $0.count }
            return nativeCounts == legacyCounts
        }
    }

    /// Returns nil only for a null reference; a non-null ID must resolve in this catalog.
    static func resolvePokemonName(_ pokemonID: Int?, from names: [Int: String]) throws -> String? {
        guard let pokemonID else { return nil }
        guard let name = names[pokemonID] else {
            throw NativeCatalogError.validation("Native encounter references a missing Pokémon")
        }
        return name
    }

    private struct ItemValues: Hashable {
        let game: String
        let nameIndex: Int
        let name: String
        let canonicalName: String
        let generationIntroduced: Int
        let imageName: String
        let itemType: Int
        let itemDescription: String
        let bulbapediaURL: String
        let pokemonDBURL: String?

        init(_ value: NativeCatalogItem) {
            game = value.dataset
            nameIndex = value.nameIndex
            name = value.name
            canonicalName = value.canonicalName
            generationIntroduced = value.generationIntroduced
            imageName = value.imageName
            itemType = value.itemType
            itemDescription = value.itemDescription
            bulbapediaURL = URL(string: value.bulbapediaURL)?.absoluteString ?? value.bulbapediaURL
            pokemonDBURL = value.pokemonDBURL.flatMap { URL(string: $0)?.absoluteString }
        }

        init(_ value: StoredItem) {
            game = value.game.rawValue
            nameIndex = Int(value.i_nameIndex)
            name = value.name
            canonicalName = value.canonicalName
            generationIntroduced = value.generationIntroduced.rawValue
            imageName = value.imageName
            itemType = value.itemType.rawValue
            itemDescription = value.itemDescription
            bulbapediaURL = value.bulbapediaURL.absoluteString
            pokemonDBURL = value.pokemonDBURL?.absoluteString
        }
    }

    private static func itemsMatch(_ native: [NativeCatalogItem], _ legacy: [StoredItem]) -> Bool {
        let nativeValues = native.map(ItemValues.init)
        let legacyValues = legacy.map(ItemValues.init)
        return orderedTieGroupsMatch(nativeValues, legacyValues) {
            ItemOrderKey(nameIndex: $0.nameIndex, generationIntroduced: $0.generationIntroduced)
        }
    }

    private struct BagValues: Equatable {
        let itemName: String
        let itemDescription: String
        let cost: Int?
        let sell: Int?
        let pocket: String?

        init?(_ value: NativeBagItemInfo?, itemName: String) {
            guard let value else { return nil }
            self.itemName = itemName
            itemDescription = value.itemDescription
            cost = value.cost
            sell = value.sell
            pocket = value.pocket
        }

        init(_ value: StoredBagItemInfo, itemName: String) {
            self.itemName = itemName
            itemDescription = value.itemDescription
            cost = value.cost?.intValue
            sell = value.sell?.intValue
            pocket = value.pocket?.rawValue
        }
    }

    private struct BerryValues: Equatable {
        let itemName: String
        let itemDescription: String
        let firmness: String?
        let spicy: Int?
        let dry: Int?
        let sweet: Int?
        let bitter: Int?
        let sour: Int?
        let sizeInCm: Double

        init?(_ value: NativeBerryItemInfo?, itemName: String) {
            guard let value else { return nil }
            self.itemName = itemName
            itemDescription = value.itemDescription
            firmness = value.firmness
            spicy = value.spicy
            dry = value.dry
            sweet = value.sweet
            bitter = value.bitter
            sour = value.sour
            sizeInCm = value.sizeInCm
        }

        init(_ value: StoredBerryItemInfo, itemName: String) {
            self.itemName = itemName
            itemDescription = value.itemDescription
            firmness = value.firmness?.rawValue
            spicy = Self.optionalInteger(value.value(forKey: "spicy"))
            dry = Self.optionalInteger(value.value(forKey: "dry"))
            sweet = Self.optionalInteger(value.value(forKey: "sweet"))
            bitter = Self.optionalInteger(value.value(forKey: "bitter"))
            sour = Self.optionalInteger(value.value(forKey: "sour"))
            sizeInCm = (value.value(forKey: "sizeInCm") as? NSNumber)?.doubleValue ?? 0
        }

        private static func optionalInteger(_ value: Any?) -> Int? {
            (value as? NSNumber)?.intValue
        }
    }
}
