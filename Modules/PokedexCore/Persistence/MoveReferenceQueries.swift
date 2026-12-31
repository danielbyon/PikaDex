import Foundation
import SQLiteData

/// Reads stable catalog identities through the caller's connection.
///
/// Local row IDs stay inside each read.
public struct MoveReferenceQueries {
  /// Identifies a move by dataset, catalog index and name.
  public struct MoveKey: Codable, Equatable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public let game: String
    /// Numeric identifier of a move within its dataset.
    public let moveIndex: Int
    /// Name of the move entry.
    public let name: String

    /// Identifies a move by game, index and name.
    public init(game: String, moveIndex: Int, name: String) {
      self.game = game
      self.moveIndex = moveIndex
      self.name = name
    }
  }

  /// Identifies a form within a species and dataset.
  public struct FormKey: Codable, Equatable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public let game: String
    public let speciesIndex, ordinal: Int
    /// Name of the specific Pokémon form.
    public let formName: String

    /// Identifies a form by dataset, species, position and name.
    public init(game: String, speciesIndex: Int, ordinal: Int, formName: String) {
      self.game = game
      self.speciesIndex = speciesIndex
      self.ordinal = ordinal
      self.formName = formName
    }
  }

  /// Species referenced by a move or evolution.
  public struct Species: Codable, Equatable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public let game: String
    /// Species number shared by its forms.
    public let speciesIndex: Int
    /// Species name in this dataset.
    public let name: String
  }

  /// A numbered machine and the move it teaches.
  public struct Machine: Codable, Equatable, Sendable {
    public let game, kind: String
    /// Number printed on the machine.
    public let number: Int
    /// Move associated with this entry.
    public let move: MoveKey
  }

  /// A form's method of learning a particular move.
  public struct Entry: Codable, Equatable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public let game: String
    /// Pokémon form that learns the move.
    public let form: FormKey
    /// How this form learns the move.
    public let method: String
    /// Level associated with this entry.
    public let level: Int
    /// Move associated with this entry.
    public let move: MoveKey
    /// Machine that teaches this move.
    public let machine: Machine?
    /// Present when the caller requested breeding detail.
    ///
    /// A fatherless entry has an empty array.
    public let fathers: [Species]?
  }

  /// Values returned by the reference query.
  public struct Payload: Codable, Equatable, Sendable { public let name, data: String }

  /// Identifies an item within a dataset.
  public struct ItemKey: Codable, Equatable, Sendable { public let game, name: String }

  /// An evolution linking two Pokémon forms.
  public struct Evolution: Codable, Equatable, Sendable {
    public let game, family: String
    public let from, to: FormKey
    /// Trigger for this evolution.
    public let method: Payload
    public let condition, condition2: Payload?
    /// Move associated with this entry.
    public let move: MoveKey?
    /// Pokémon associated with this record.
    public let pokemon: Species?
    /// Ability referenced by the evolution, if any.
    public let ability: String?
    /// Item associated with this record.
    public let item: ItemKey?

    /// Encodes both condition slots and omits unused references.
    public func encode(to encoder: Encoder) throws {
      var values = encoder.container(keyedBy: CodingKeys.self)
      try values.encode(game, forKey: .game)
      try values.encode(family, forKey: .family)
      try values.encode(from, forKey: .from)
      try values.encode(to, forKey: .to)
      try values.encode(method, forKey: .method)
      // Both numbered slots appear on the wire, even when only the second has a value.
      try values.encode(condition, forKey: .condition)
      try values.encode(condition2, forKey: .condition2)
      try values.encodeIfPresent(move, forKey: .move)
      try values.encodeIfPresent(pokemon, forKey: .pokemon)
      try values.encodeIfPresent(ability, forKey: .ability)
      try values.encodeIfPresent(item, forKey: .item)
    }
  }

  /// Move information for a specific dataset.
  public struct Detail: Codable, Equatable, Sendable {
    /// Game or aggregate dataset this entry belongs to.
    public let game: String
    /// Numeric identifier of a move within its dataset.
    public let moveIndex: Int
    public let name, canonicalName, type, category: String
    /// Game generation for this entry.
    public let generation: Int
    public let accuracy, power, pp, maxPP: Int?
    /// Turn order modifier for the move.
    public let priority: Int
    public let moveDescription, targetDescription: String
    public let targetSelf, targetAlly1, targetAlly2, targetEnemy1, targetEnemy2, targetEnemy3: Bool
    public let bulbapediaURL, pokemonDBURL: String

    /// Encodes the reference row, including nulls for missing fields.
    public func encode(to encoder: Encoder) throws {
      var values = encoder.container(keyedBy: CodingKeys.self)
      try values.encode(game, forKey: .game)
      try values.encode(moveIndex, forKey: .moveIndex)
      try values.encode(name, forKey: .name)
      try values.encode(canonicalName, forKey: .canonicalName)
      try values.encode(type, forKey: .type)
      try values.encode(category, forKey: .category)
      try values.encode(generation, forKey: .generation)
      try values.encode(accuracy, forKey: .accuracy)
      try values.encode(power, forKey: .power)
      try values.encode(pp, forKey: .pp)
      try values.encode(maxPP, forKey: .maxPP)
      try values.encode(priority, forKey: .priority)
      try values.encode(moveDescription, forKey: .moveDescription)
      try values.encode(targetDescription, forKey: .targetDescription)
      try values.encode(targetSelf, forKey: .targetSelf)
      try values.encode(targetAlly1, forKey: .targetAlly1)
      try values.encode(targetAlly2, forKey: .targetAlly2)
      try values.encode(targetEnemy1, forKey: .targetEnemy1)
      try values.encode(targetEnemy2, forKey: .targetEnemy2)
      try values.encode(targetEnemy3, forKey: .targetEnemy3)
      try values.encode(bulbapediaURL, forKey: .bulbapediaURL)
      try values.encode(pokemonDBURL, forKey: .pokemonDBURL)
    }
  }

  private let reader: any DatabaseReader

  /// Runs reference queries against the supplied catalog reader.
  public init(reader: any DatabaseReader) { self.reader = reader }

  /// Resolves all three parts of the move key.
  ///
  /// A move absent from this game returns nil.
  public func detail(_ key: MoveKey) throws -> Detail? {
    try reader.read { db in
      guard
        let move =
          try NativeMove.where({ $0.dataset.eq(key.game) && $0.moveIndex.eq(key.moveIndex) && $0.name.eq(key.name) })
          .fetchOne(db)
      else { return nil }
      guard PokemonType(rawValue: move.type) != nil, MoveCategory(rawValue: move.category) != nil,
        Generation(rawValue: move.generationIntroduced) != nil
      else { throw NativeCatalogError.validation("Invalid move type, category or generation for \(key)") }
      return Detail(
        game: move.dataset,
        moveIndex: move.moveIndex,
        name: move.name,
        canonicalName: move.canonicalName,
        type: move.type,
        category: move.category,
        generation: move.generationIntroduced,
        accuracy: move.accuracy,
        power: move.power,
        pp: move.pp,
        maxPP: move.maxPP,
        priority: move.priority,
        moveDescription: move.moveDescription,
        targetDescription: move.targetDescription,
        targetSelf: move.targetSelf,
        targetAlly1: move.targetAlly1,
        targetAlly2: move.targetAlly2,
        targetEnemy1: move.targetEnemy1,
        targetEnemy2: move.targetEnemy2,
        targetEnemy3: move.targetEnemy3,
        bulbapediaURL: move.bulbapediaURL,
        pokemonDBURL: move.pokemonDBURL,
      )
    }
  }

  /// Fetches the machines for a given game.
  public func machines(for key: MoveKey) throws -> [Machine] {
    try reader.read { db in
      let rows = try NativeMachine.where { $0.dataset.eq(key.game) }.join(NativeMove.all) { $0.moveID.eq($1.id) }
        .where { _, move in move.moveIndex.eq(key.moveIndex) && move.name.eq(key.name) }
        .order { machine, _ in (machine.type, machine.number) }.fetchAll(db)
      return try rows.map { try Self.machine($0.0, move: Self.key($0.1)) }
    }
  }

  private static func key(_ move: NativeMove) -> MoveKey {
    .init(game: move.dataset, moveIndex: move.moveIndex, name: move.name)
  }

  private static func machine(_ machine: NativeMachine, move: MoveKey) throws -> Machine {
    guard machine.dataset == move.game, let kind = MachineType(intValue: machine.type) else {
      throw NativeCatalogError.validation(
        "Invalid move dataset or machine kind for \(machine.dataset) machine \(machine.number)"
      )
    }
    return .init(game: machine.dataset, kind: kind.rawValue, number: machine.number, move: move)
  }

  private static func formID(_ key: FormKey, in db: Database) throws -> Int {
    let id = try NativePokemon.where { $0.dataset.eq(key.game) && $0.speciesIndex.eq(key.speciesIndex) }
      .join(NativePokemonForm.all) { $0.id.eq($1.pokemonID) }
      .where { _, form in form.ordinal.eq(key.ordinal) && form.name.eq(key.formName) }.select { _, form in form.id }
      .fetchOne(db)
    guard let id else { throw NativeCatalogError.validation("Missing catalog form \(key)") }
    return id
  }

  private enum MachineMove: AliasName {}

  @Selection
  fileprivate struct EntryRow {
    let entry: NativeLearnsetEntry
    let species: NativePokemon
    let form: NativePokemonForm
    let move: NativeMove?
    let machine: NativeMachine?
    let machineMoveGame: String?
    let machineMoveIndex: Int?
    let machineMoveName: String?
  }

  /// Returns ordered acquisitions for an exact form.
  ///
  /// The level cap includes moves learned at that level.
  public func learnset(
    for form: FormKey,
    method: LearnsetType,
    maxLevel: Int? = nil,
    named name: String? = nil,
    includingFathers: Bool = false,
  ) throws -> [Entry] {
    try reader.read { db in
      let id = try Self.formID(form, in: db)
      var query = NativeLearnsetEntry.where { $0.formID.eq(id) && $0.method.eq(method.rawValue) }
      if let maxLevel {
        guard method == .level else { throw NativeCatalogError.validation("A level cap requires a Level learnset") }
        query = query.where { $0.level.lte(maxLevel) }
      }
      if let name {
        let canonical = name.normalizedForSearch
        let ids = try NativeMove.where { $0.dataset.eq(form.game) && $0.canonicalName.eq(canonical) }.limit(2)
          .select(\.id).fetchAll(db)
        guard ids.count <= 1 else { throw NativeCatalogError.validation("Ambiguous move name \(name) in \(form.game)") }
        guard let moveID = ids.first else { return [] }
        query = query.where { $0.moveID.eq(moveID) }
      }
      return try Self.entries(
        query,
        db: db,
        game: form.game,
        method: method,
        reverse: false,
        includingFathers: includingFathers,
      )
    }
  }

  /// Reverse machine reads follow the linked machine's move index.
  ///
  /// National entries may retain a source-game machine.
  public func learners(of key: MoveKey, method: LearnsetType) throws -> [Entry] {
    try reader.read { db in
      let target = NativeMove.where {
        $0.dataset.eq(key.game) && $0.moveIndex.eq(key.moveIndex) && $0.name.eq(key.name)
      }
      guard try target.fetchCount(db) == 1 else { return [] }
      var query = NativeLearnsetEntry.where { $0.dataset.eq(key.game) && $0.method.eq(method.rawValue) }
      let indexedMoves = NativeMove.where { $0.moveIndex.eq(key.moveIndex) }.select(\.id)
      if method == .machine {
        let machineIDs = NativeMachine.where { $0.moveID.in(indexedMoves) }.select { Optional($0.id) }
        query = query.where { $0.machineID.in(machineIDs) }
      } else {
        query = query.where { $0.moveID.in(indexedMoves) }
      }
      return try Self.entries(query, db: db, game: key.game, method: method, reverse: true, includingFathers: false)
    }
  }

  private static func entries(
    _ base: Where<NativeLearnsetEntry>,
    db: Database,
    game: String,
    method: LearnsetType,
    reverse: Bool,
    includingFathers: Bool,
  ) throws -> [Entry] {
    var query = base.join(NativePokemonForm.all) { $0.formID.eq($1.id) }
      .join(NativePokemon.all) { _, form, species in form.pokemonID.eq(species.id) }
      .leftJoin(NativeMove.all) { entry, _, _, move in entry.moveID.eq(move.id) }
      .leftJoin(NativeMachine.all) { entry, _, _, _, machine in entry.machineID.eq(machine.id) }
      .leftJoin(NativeMove.as(MachineMove.self).all) { _, _, _, _, machine, move in machine.moveID.eq(move.id) }
    if reverse {
      query = query.where { _, _, species, _, _, _ in species.dataset.eq(game) }
        .order { _, form, species, _, _, _ in (species.speciesIndex, form.ordinal) }
    }
    switch method {
    case .level: query = query.order { entry, _, _, move, _, _ in (entry.level, move.name) }
    case .machine:
      if reverse {
        query = query.order { _, _, _, _, machine, _ in (machine.number, machine.type) }
      } else {
        query = query.order { _, _, _, _, machine, _ in (machine.type, machine.number) }
      }
    case .breeding, .tutoring: query = query.order { _, _, _, move, _, _ in move.name }
    }
    let rows =
      try query.select { entry, form, species, move, machine, linked in
        EntryRow.Columns(
          entry: entry,
          species: species,
          form: form,
          move: move,
          machine: machine,
          machineMoveGame: linked.dataset,
          machineMoveIndex: linked.moveIndex,
          machineMoveName: linked.name,
        )
      }
      .fetchAll(db)
    var fathersByEntry: [Int: [Species]] = [:]
    if includingFathers && !rows.isEmpty {
      guard method == .breeding else {
        throw NativeCatalogError.validation("Father lookup requires a breeding entry, got \(method.rawValue)")
      }
      let ids = base.select(\.id)
      let links = try NativeLearnsetFather.where { $0.entryID.in(ids) }
        .leftJoin(NativePokemon.all) { $0.pokemonID.eq($1.id) }
        .order { link, species in (link.entryID, species.name, species.speciesIndex) }.fetchAll(db)
      for (link, father) in links {
        guard let father, father.dataset == game else {
          throw NativeCatalogError.validation("Missing or wrong-game father for \(game) learnset entry \(link.entryID)")
        }
        fathersByEntry[link.entryID, default: []]
          .append(Species(game: father.dataset, speciesIndex: father.speciesIndex, name: father.name))
      }
    }
    return try rows.map { row in
      let entry = row.entry
      guard let move = row.move, move.dataset == game, row.species.dataset == game, entry.dataset == game else {
        throw NativeCatalogError.validation("Invalid move or form dataset for \(game) learnset entry \(entry.id)")
      }
      var machine: Machine?
      if method == .machine {
        guard let linked = row.machine, let dataset = row.machineMoveGame, let index = row.machineMoveIndex,
          let name = row.machineMoveName, game == Game.national.rawValue || linked.dataset == game
        else {
          throw NativeCatalogError.validation("Missing or wrong-game machine for \(game) learnset entry \(entry.id)")
        }
        machine = try Self.machine(linked, move: .init(game: dataset, moveIndex: index, name: name))
      }
      let form = FormKey(
        game: row.species.dataset,
        speciesIndex: row.species.speciesIndex,
        ordinal: row.form.ordinal,
        formName: row.form.name,
      )
      let fathers = includingFathers ? fathersByEntry[entry.id, default: []] : nil
      return Entry(
        game: entry.dataset,
        form: form,
        method: entry.method,
        level: entry.level,
        move: Self.key(move),
        machine: machine,
        fathers: fathers,
      )
    }
  }
}

extension MoveReferenceQueries {
  private enum ToForm: AliasName {}
  private enum ToSpecies: AliasName {}

  @Selection
  fileprivate struct FamilyRow {
    let evolution: NativeEvolution?
    let fromGame: String?
    let fromIndex: Int?
    let fromOrdinal: Int?
    let fromName: String?
    let toGame: String?
    let toIndex: Int?
    let toOrdinal: Int?
    let toName: String?
  }

  /// Returns the form's recorded family list.
  ///
  /// A stored evolution can be absent from every list.
  public func family(of form: FormKey) throws -> [Evolution] {
    try reader.read { db in
      let id = try Self.formID(form, in: db)
      let members = NativeFormEvolution.where { $0.formID.eq(id) }
        .leftJoin(NativeEvolution.all) { $0.evolutionID.eq($1.id) }
        .leftJoin(NativePokemonForm.all) { _, evo, from in evo.fromFormID.eq(from.id) }
        .leftJoin(NativePokemon.all) { _, _, from, species in from.pokemonID.eq(species.id) }
        .leftJoin(NativePokemonForm.as(ToForm.self).all) { _, evo, _, _, to in evo.toFormID.eq(to.id) }
        .leftJoin(NativePokemon.as(ToSpecies.self).all) { _, _, _, _, to, species in to.pokemonID.eq(species.id) }
      // The legacy family list orders by endpoints. Payloads break ties between alternate conditions.
      let rows =
        try members.order { _, _, from, source, to, target in
          (source.speciesIndex, from.ordinal, target.speciesIndex, to.ordinal)
        }
        .order { _, evo, _, _, _, _ in
          (
            evo.methodName, evo.methodData, evo.conditionName, evo.conditionData, evo.conditionName2,
            evo.conditionData2,
          )
        }
        .select { _, evo, from, source, to, target in
          FamilyRow.Columns(
            evolution: evo,
            fromGame: source.dataset,
            fromIndex: source.speciesIndex,
            fromOrdinal: from.ordinal,
            fromName: from.name,
            toGame: target.dataset,
            toIndex: target.speciesIndex,
            toOrdinal: to.ordinal,
            toName: to.name,
          )
        }
        .fetchAll(db)
      return try rows.map { row in
        guard let evo = row.evolution, evo.dataset == form.game, row.fromGame == form.game, row.toGame == form.game,
          let fromIndex = row.fromIndex, let fromOrdinal = row.fromOrdinal, let fromName = row.fromName,
          let toIndex = row.toIndex, let toOrdinal = row.toOrdinal, let toName = row.toName
        else { throw NativeCatalogError.validation("Missing or wrong-game evolution endpoint for \(form)") }
        return try Self.evolution(
          evo,
          in: db,
          from: .init(game: form.game, speciesIndex: fromIndex, ordinal: fromOrdinal, formName: fromName),
          to: .init(game: form.game, speciesIndex: toIndex, ordinal: toOrdinal, formName: toName),
        )
      }
    }
  }

  private static func evolution(
    _ row: NativeEvolution,
    in db: Database,
    from: FormKey,
    to: FormKey,
  ) throws -> Evolution {
    let context = "\(row.dataset) \(from.formName) → \(to.formName)"
    func condition(_ name: String?, _ data: String?) throws -> Payload? {
      if name == nil && data == nil { return nil }
      guard let name, let data else { throw NativeCatalogError.validation("Incomplete condition for \(context)") }
      let valid: Bool
      switch name {
      case "haveAbility", "deviceHeldUpsideDown": valid = data.isEmpty
      case "gender": valid = Gender(rawValue: data) != nil
      case "partyMemberType": valid = PokemonType(rawValue: data) != nil
      case "region": valid = Region(rawValue: data) != nil
      case "timeOfDay": valid = TimeOfDay(rawValue: data) != nil
      case "weather": valid = Weather(rawValue: data) != nil
      case "other": valid = true
      default: valid = false
      }
      guard valid else { throw NativeCatalogError.validation("Invalid condition \(name)(\(data)) for \(context)") }
      return Payload(name: name, data: data)
    }

    let first = try condition(row.conditionName, row.conditionData)
    let second = try condition(row.conditionName2, row.conditionData2)
    let needsAbility = first?.name == "haveAbility" || second?.name == "haveAbility"
    guard needsAbility == (row.abilityName != nil) else {
      throw NativeCatalogError.validation("Invalid ability condition for \(context)")
    }
    if let ability = row.abilityName, try NativeAbility.where({ $0.name.eq(ability) }).fetchCount(db) != 1 {
      throw NativeCatalogError.validation("Missing ability \(ability) for \(context)")
    }

    var move: MoveKey?
    var pokemon: Species?
    var item: ItemKey?
    let data = row.methodData
    switch row.methodName {
    case "levelUpKnowingMove":
      guard let id = row.moveID, let target = try NativeMove.where({ $0.id.eq(id) }).fetchOne(db),
        target.dataset == row.dataset
      else { throw NativeCatalogError.validation("Missing or wrong-game move for \(context)") }
      move = Self.key(target)
    case "levelUpWithPartyMember", "tradeForPokemon":
      guard let id = row.pokemonID, let target = try NativePokemon.where({ $0.id.eq(id) }).fetchOne(db),
        target.dataset == row.dataset
      else { throw NativeCatalogError.validation("Missing or wrong-game species for \(context)") }
      pokemon = Species(game: target.dataset, speciesIndex: target.speciesIndex, name: target.name)
    case "levelUpHoldingItem", "tradeHoldingItem", "useItem":
      guard let game = row.itemDataset, game == row.dataset, let name = row.itemName, !name.isEmpty else {
        throw NativeCatalogError.validation("Missing or wrong-game item key for \(context)")
      }
      item = ItemKey(game: game, name: name)
    case "levelUp":
      guard let level = Int(data), String(level) == data else {
        throw NativeCatalogError.validation("Invalid evolution level \(data) for \(context)")
      }
    case "trade", "friendship":
      guard data.isEmpty else {
        throw NativeCatalogError.validation("Unexpected \(row.methodName) payload for \(context)")
      }
    case "completeBattlePerformingAction", "levelUpInArea", "levelUpWithStats", "other", "trainerAction": break
    default: throw NativeCatalogError.validation("Unknown evolution method \(row.methodName) for \(context)")
    }
    if (move != nil || pokemon != nil || item != nil) && !data.isEmpty {
      throw NativeCatalogError.validation("Unexpected \(row.methodName) payload for \(context)")
    }
    return Evolution(
      game: row.dataset,
      family: row.familyName,
      from: from,
      to: to,
      method: Payload(name: row.methodName, data: data),
      condition: first,
      condition2: second,
      move: move,
      pokemon: pokemon,
      ability: row.abilityName,
      item: item,
    )
  }
}
