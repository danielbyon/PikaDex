import XCTest

final class ScenariosTests: XCTestCase {
    @MainActor func test_dualduoouter_Preview() throws {
        try compare("dual.duo.outer")
    }
    @MainActor func test_dualaccessibilitycompact_Preview() throws {
        try compare("dual.accessibility.compact")
    }
    @MainActor func test_dualfailureretained_Preview() throws {
        try compare("dual.failure.retained")
    }
    @MainActor func test_dualfailureinitial_Preview() throws {
        try compare("dual.failure.initial")
    }
    @MainActor func test_dualloading_Preview() throws {
        try compare("dual.loading")
    }
    @MainActor func test_dualequaltypesempty_Preview() throws {
        try compare("dual.equal-types.empty")
    }
    @MainActor func test_dualearliergeneration_Preview() throws {
        try compare("dual.earlier-generation")
    }
    @MainActor func test_dualformsnarrow_Preview() throws {
        try compare("dual.forms.narrow")
    }
    @MainActor func test_componentspritecandy_Preview() throws {
        try compare("component.sprite.candy")
    }
    @MainActor func test_componentbadgeblue_Preview() throws {
        try compare("component.badge.blue")
    }
    @MainActor func test_componentrowcharizard_Preview() throws {
        try compare("component.row.charizard")
    }
    @MainActor func test_componentgridoffense_Preview() throws {
        try compare("component.grid.offense")
    }
    @MainActor func test_componentgriddefense_Preview() throws {
        try compare("component.grid.defense")
    }
    @MainActor func test_componenteffectivenessquarter_Preview() throws {
        try compare("component.effectiveness.quarter")
    }
    @MainActor func test_componenteffectivenessdouble_Preview() throws {
        try compare("component.effectiveness.double")
    }
    @MainActor func test_componentselectorprimary_Preview() throws {
        try compare("component.selector.primary")
    }
    @MainActor func test_dualdestinationfailure_Preview() throws {
        try compare("dual.destination.failure")
    }
    @MainActor func test_dualduoinner_Preview() throws {
        try compare("dual.duo.inner")
    }
    @MainActor func test_dualwatergroundregular_Preview() throws {
        try compare("dual.water-ground.regular")
    }
    @MainActor func test_dualdefaultcompact_Preview() throws {
        try compare("dual.default.compact")
    }
}
