import DatabasePipelineSupport
import PokedexCore

extension MoveReferenceQueries {
    /// Ordered results encoded by the verification stage and compared with the independent capture.
    struct Readback: Encodable {
        let nationalIceBeamDetail: [Detail]
        let swordWishDetail: [Detail]
        let redThunderShockDetail: [Detail]
        let fireRedThunderShockDetail: [Detail]
        let redWishDetail: [Detail]
        let nationalIceBeamWrongIndexDetail: [Detail]
        let nationalIceBeamMachines: [Machine]
        let swordIceBeamMachines: [Machine]
        let nationalSurfMachines: [Machine]
        let legendsArceusIceBeamMachines: [Machine]
        let swordWishMachines: [Machine]
        let fireRedPikachuLevel: [Entry]
        let fireRedPikachuLevelAtMost11: [Entry]
        let fireRedPikachuLevelAtMost0: [Entry]
        let fireRedPikachuMachine: [Entry]
        let fireRedPikachuBreeding: [Entry]
        let fireRedPikachuTutoring: [Entry]
        let nationalMrRimeIceBeamMachine: [Entry]
        let swordPikachuWishFathers: [Entry]
        let nationalTurtwigEarthPowerFathers: [Entry]
        let swordPikachuRecoverFathers: [Entry]
        let nationalIceBeamMachineLearners: [Entry]
        let swordWishMachineLearners: [Entry]
        let swordWishBreedingLearners: [Entry]
        let fireRedThunderShockLevelLearners: [Entry]
        let fireRedSoftBoiledTutoringLearners: [Entry]
        let nationalAipomFamily: [Evolution]
        let nationalAmbipomFamily: [Evolution]
        let nationalGoomyFamily: [Evolution]
        let legendsArceusGoomyFamily: [Evolution]
        let fireRedPikachuFamily: [Evolution]
        let fireRedDittoFamily: [Evolution]
    }

    func readback() throws -> Readback {
        func move(_ game: Game, _ index: Int, _ name: String) -> MoveKey {
            MoveKey(game: game.rawValue, moveIndex: index, name: name)
        }
        func form(_ game: Game, _ index: Int, _ name: String) -> FormKey {
            FormKey(game: game.rawValue, speciesIndex: index, ordinal: 0, formName: name)
        }
        func details(_ key: MoveKey) throws -> [Detail] {
            try self.detail(key).map { [$0] } ?? []
        }
        let iceBeam = move(.national, 406, "Ice Beam")
        let wish = move(.sword, 920, "Wish")
        let thunderShock = move(.fireRed, 858, "Thunder Shock")
        let pikachu = form(.fireRed, 25, "Pikachu")
        let swordPikachu = form(.sword, 25, "Pikachu")
        return try Readback(
            nationalIceBeamDetail: details(iceBeam),
            swordWishDetail: details(wish),
            redThunderShockDetail: details(move(.red, 858, "Thunder Shock")),
            fireRedThunderShockDetail: details(thunderShock),
            redWishDetail: details(move(.red, 920, "Wish")),
            nationalIceBeamWrongIndexDetail: details(move(.national, 68, "Ice Beam")),
            nationalIceBeamMachines: self.machines(for: iceBeam),
            swordIceBeamMachines: self.machines(for: move(.sword, 406, "Ice Beam")),
            nationalSurfMachines: self.machines(for: move(.national, 816, "Surf")),
            legendsArceusIceBeamMachines: self.machines(for: move(.legendsArceus, 406, "Ice Beam")),
            swordWishMachines: self.machines(for: wish),
            fireRedPikachuLevel: self.learnset(for: pikachu, method: .level),
            fireRedPikachuLevelAtMost11: self.learnset(for: pikachu, method: .level, maxLevel: 11),
            fireRedPikachuLevelAtMost0: self.learnset(for: pikachu, method: .level, maxLevel: 0),
            fireRedPikachuMachine: self.learnset(for: pikachu, method: .machine),
            fireRedPikachuBreeding: self.learnset(for: pikachu, method: .breeding),
            fireRedPikachuTutoring: self.learnset(for: pikachu, method: .tutoring),
            nationalMrRimeIceBeamMachine: self.learnset(for: form(.national, 866, "Mr. Rime"), method: .machine, named: "Ice Beam"),
            swordPikachuWishFathers: self.learnset(for: swordPikachu, method: .breeding, named: "Wish", includingFathers: true),
            nationalTurtwigEarthPowerFathers: self.learnset(for: form(.national, 387, "Turtwig"), method: .breeding, named: "Earth Power", includingFathers: true),
            swordPikachuRecoverFathers: self.learnset(for: swordPikachu, method: .breeding, named: "Recover", includingFathers: true),
            nationalIceBeamMachineLearners: self.learners(of: iceBeam, method: .machine),
            swordWishMachineLearners: self.learners(of: wish, method: .machine),
            swordWishBreedingLearners: self.learners(of: wish, method: .breeding),
            fireRedThunderShockLevelLearners: self.learners(of: thunderShock, method: .level),
            fireRedSoftBoiledTutoringLearners: self.learners(of: move(.fireRed, 755, "Soft-Boiled"), method: .tutoring),
            nationalAipomFamily: self.family(of: form(.national, 190, "Aipom")),
            nationalAmbipomFamily: self.family(of: form(.national, 424, "Ambipom")),
            nationalGoomyFamily: self.family(of: form(.national, 704, "Goomy")),
            legendsArceusGoomyFamily: self.family(of: form(.legendsArceus, 704, "Goomy")),
            fireRedPikachuFamily: self.family(of: pikachu),
            fireRedDittoFamily: self.family(of: form(.fireRed, 132, "Ditto"))
        )
    }
}
