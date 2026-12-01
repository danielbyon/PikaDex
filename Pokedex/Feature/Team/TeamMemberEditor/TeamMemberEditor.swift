//
//  TeamMemberEditor.swift
//  
//
//  Created by Daniel Byon on 10/31/22.
//

import PokedexUI
import SwiftUI

struct TeamMemberEditor: View {

    @Environment(\.horizontalSizeClass) private var horizontalSizeClass
    @ObservedObject var viewModel: TeamMemberViewModel
    var continuity: ContentViewContinuityProbe? = nil

    var body: some View {
        Form {
            Section {
                TextField("Nickname", text: viewModel.binding(for: \.nickname))
                    .monospacedBody()
                TeamMemberLevel(level: $viewModel.level)

                if viewModel.game.datasetFeatures.showsAbilities {
                    NavigationLink {
                        SelectAbility(
                            pokemonForm: viewModel.pokemonForm,
                            game: viewModel.game,
                            currentAbility: viewModel.ability
                        ) { ability in
                            viewModel.ability = ability
                        }
                    } label: {
                        HStack {
                            Text("Ability")
                                .monospacedBody()
                            Spacer()
                            if let ability = viewModel.ability {
                                Text(ability.name)
                            }
                        }
                        .monospacedBody()
                        .contentShape(Rectangle())
                    }
                }

                NavigationLink {
                    SelectItem(
                        game: viewModel.game,
                        currentItem: viewModel.heldItem
                    ) { item in
                        viewModel.heldItem = item
                    }
                } label: {
                    if let heldItem = viewModel.heldItem {
                        HStack {
                            Text("Held Item")
                                .monospacedBody()
                            Spacer()
                            ItemCell(item: heldItem)
                        }
                        .contentShape(Rectangle())
                    } else {
                        Text("Select Item")
                            .monospacedBody()
                    }
                }

                NavigationLink {
                    SelectNature() { nature in
                        viewModel.nature = nature
                    }
                } label: {
                    HStack {
                        Text("Nature")
                        Spacer()
                        Text(viewModel.nature.name)
                    }
                    .monospacedBody()
                    .contentShape(Rectangle())
                }

                Picker("Happiness", selection: viewModel.binding(for: \.happiness)) {
                    ForEach(0..<256) {
                        Text("\($0)")
                            .monospacedBody()
                    }
                }

                SegmentedControl(selectedSegment: viewModel.binding(for: \.gender))
                Picker("Shiny", selection: viewModel.binding(for: \.isShiny)) {
                    Text("shiny")
                        .tag(true)
                    Text("not Shiny")
                        .tag(false)
                }
                .pickerStyle(.segmented)
            }

            Section {
                NavigationLink {
                    SelectTeamMemberMove(
                        pokemonForm: viewModel.pokemonForm,
                        currentMove: viewModel.move1
                    ) { move in
                        viewModel.move1 = move
                    }
                } label: {
                    if let move1 = viewModel.move1 {
                        MoveCell(move: move1)
                    } else {
                        makeSelectMoveCell(number: 1)
                    }
                }

                NavigationLink {
                    SelectTeamMemberMove(
                        pokemonForm: viewModel.pokemonForm,
                        currentMove: viewModel.move2
                    ) { move in
                        viewModel.move2 = move
                    }
                } label: {
                    if let move2 = viewModel.move2 {
                        MoveCell(move: move2)
                    } else {
                        makeSelectMoveCell(number: 2)
                    }
                }

                NavigationLink {
                    SelectTeamMemberMove(
                        pokemonForm: viewModel.pokemonForm,
                        currentMove: viewModel.move3
                    ) { move in
                        viewModel.move3 = move
                    }
                } label: {
                    if let move3 = viewModel.move3 {
                        MoveCell(move: move3)
                    } else {
                        makeSelectMoveCell(number: 3)
                    }
                }

                NavigationLink {
                    SelectTeamMemberMove(
                        pokemonForm: viewModel.pokemonForm,
                        currentMove: viewModel.move4
                    ) { move in
                        viewModel.move4 = move
                    }
                } label: {
                    if let move4 = viewModel.move4 {
                        MoveCell(move: move4)
                    } else {
                        makeSelectMoveCell(number: 4)
                    }
                }
            } header: {
                SectionHeader("Moves")
            }

            Group {
                makeStatSection(
                    title: "HP",
                    value: viewModel.teamMember.hp.baseValue,
                    ivRange: viewModel.ivRange,
                    evRange: viewModel.remainingEVRange(forStatType: .hp),
                    iv: viewModel.binding(for: \.hp.iv),
                    ev: viewModel.binding(for: \.hp.ev),
                    isCalculated: viewModel.binding(for: \.hp.isCalculated),
                    manualValue: viewModel.binding(for: \.hp.value)
                )

                makeStatSection(
                    title: "Attack",
                    value: viewModel.teamMember.attack.baseValue,
                    ivRange: viewModel.ivRange,
                    evRange: viewModel.remainingEVRange(forStatType: .attack),
                    iv: viewModel.binding(for: \.attack.iv),
                    ev: viewModel.binding(for: \.attack.ev),
                    isCalculated: viewModel.binding(for: \.attack.isCalculated),
                    manualValue: viewModel.binding(for: \.attack.value)
                )

                makeStatSection(
                    title: "Defense",
                    value: viewModel.teamMember.defense.baseValue,
                    ivRange: viewModel.ivRange,
                    evRange: viewModel.remainingEVRange(forStatType: .defense),
                    iv: viewModel.binding(for: \.defense.iv),
                    ev: viewModel.binding(for: \.defense.ev),
                    isCalculated: viewModel.binding(for: \.defense.isCalculated),
                    manualValue: viewModel.binding(for: \.defense.value)
                )

                    makeStatSection(
                        title: "Special Attack",
                        value: viewModel.teamMember.specialAttack.baseValue,
                        ivRange: viewModel.ivRange,
                        evRange: viewModel.remainingEVRange(forStatType: .specialAttack),
                        iv: viewModel.binding(for: \.specialAttack.iv),
                        ev: viewModel.binding(for: \.specialAttack.ev),
                        isCalculated: viewModel.binding(for: \.specialAttack.isCalculated),
                        manualValue: viewModel.binding(for: \.specialAttack.value)
                    )

                if viewModel.game.teamBuildingRulesGeneration > 2 {
                    makeStatSection(
                        title: "Special Defense",
                        value: viewModel.teamMember.specialDefense.baseValue,
                        ivRange: viewModel.ivRange,
                        evRange: viewModel.remainingEVRange(forStatType: .specialDefense),
                        iv: viewModel.binding(for: \.specialDefense.iv),
                        ev: viewModel.binding(for: \.specialDefense.ev),
                        isCalculated: viewModel.binding(for: \.specialDefense.isCalculated),
                        manualValue: viewModel.binding(for: \.specialDefense.value)
                    )
                }

                makeStatSection(
                    title: "Speed",
                    value: viewModel.teamMember.speed.baseValue,
                    ivRange: viewModel.ivRange,
                    evRange: viewModel.remainingEVRange(forStatType: .speed),
                    iv: viewModel.binding(for: \.speed.iv),
                    ev: viewModel.binding(for: \.speed.ev),
                    isCalculated: viewModel.binding(for: \.speed.isCalculated),
                    manualValue: viewModel.binding(for: \.speed.value)
                )

                if viewModel.game.teamBuildingRulesGeneration < 3 {
                    makeStatSection(
                        title: "Special",
                        value: viewModel.teamMember.specialAttack.baseValue,
                        ivRange: viewModel.ivRange,
                        evRange: viewModel.remainingEVRange(forStatType: .specialAttack),
                        iv: viewModel.binding(for: \.specialAttack.iv),
                        ev: viewModel.binding(for: \.specialAttack.ev),
                        isCalculated: viewModel.binding(for: \.specialAttack.isCalculated),
                        manualValue: viewModel.binding(for: \.specialAttack.value)
                    )

                }
            }
        }
        .listStyle(.grouped)
        .navigationTitle("Edit Team Member")
        .onAppear {
            reportContinuity()
            continuity?.onTeamMemberEditorActionsReady?(
                TeamMemberEditorContinuityActions(
                    viewModel: viewModel,
                    nickname: viewModel.binding(for: \.nickname),
                    level: Binding(
                        get: { viewModel.level },
                        set: { viewModel.level = $0 }
                    ),
                    ability: Binding(
                        get: { viewModel.ability },
                        set: { viewModel.ability = $0 }
                    ),
                    move1: Binding(
                        get: { viewModel.move1 },
                        set: { viewModel.move1 = $0 }
                    )
                )
            )
        }
        .onChange(of: horizontalSizeClass) { _, _ in
            reportContinuity()
        }
        .onChange(of: viewModel.teamMember.nickname) { _, _ in
            reportContinuity()
        }
        .onChange(of: viewModel.level) { _, _ in
            reportContinuity()
        }
    }

    private func reportContinuity() {
        continuity?.onTeamMemberEditorSnapshot?(
            TeamMemberEditorContinuitySnapshot(
                generation: continuity?.transitionGeneration() ?? 0,
                horizontalSizeClass: horizontalSizeClass,
                viewModelID: ObjectIdentifier(viewModel),
                memberID: viewModel.teamMember.internalID,
                game: viewModel.game,
                pokemonName: viewModel.teamMember.pokemon,
                formName: viewModel.teamMember.formName,
                nickname: viewModel.teamMember.nickname,
                level: viewModel.level
            )
        )
    }

    private func makeSelectMoveCell(number: Int) -> some View {
        Text("Select Move \(number)")
            .monospacedBody()
    }

    private func makeStatSection(
        title: String,
        value: Int,
        ivRange: Range<Int>,
        evRange: Range<Int>,
        iv: Binding<Int>,
        ev: Binding<Int>,
        isCalculated: Binding<Bool>,
        manualValue: Binding<Int>
    ) -> some View {
        Section {
            Picker("", selection: isCalculated) {
                Text("Calculated")
                    .tag(true)
                Text("Manual")
                    .tag(false)
            }
            .pickerStyle(.segmented)

            if isCalculated.wrappedValue {
                HStack {
                    Text("Base value:")
                    Spacer()
                    Text("\(value)")
                }
                .monospacedBody()

                NavigationLink {
                    SelectValue(range: ivRange) { value in
                        iv.wrappedValue = value
                    }
                } label: {
                    StatValueCell(title: "IV", value: iv.wrappedValue)
                }

                NavigationLink {
                    SelectValue(range: evRange) { value in
                        ev.wrappedValue = value
                    }
                } label: {
                    StatValueCell(title: "EV", value: ev.wrappedValue)
                }
            } else {
                TextField(
                    "Value",
                    value: manualValue,
                    format: .number.grouping(.never),
                    prompt: Text("Value")
                )
            }
        } header: {
            SectionHeader(title)
        }
    }

}

/// Carries the editor's own bindings to a hosted continuity test.
struct TeamMemberEditorContinuityActions {
    let viewModel: TeamMemberViewModel
    let nickname: Binding<String>
    let level: Binding<Double>
    let ability: Binding<Ability?>
    let move1: Binding<Move?>
}

/// Captures edited values from the mounted editor and its current model owner.
struct TeamMemberEditorContinuitySnapshot {
    let generation: Int
    let horizontalSizeClass: UserInterfaceSizeClass?
    let viewModelID: ObjectIdentifier
    let memberID: UUID
    let game: Game
    let pokemonName: String
    let formName: String
    let nickname: String
    let level: Double
}

#if DEBUG
struct TeamMemberEditor_Previews: PreviewProvider {
    static var previews: some View {
        PreviewDependencyRoot { context in
            let team = Team.stub1
            context.teamStore.saveTeam(team, forGame: .sword)
            return TeamMemberEditor(
                viewModel: .init(
                    teamMember: team.members[0],
                    team: team
                )
            )
        }
    }
}
#endif

private struct TeamMemberLevel: View {

    @Binding var level: Double

    var body: some View {
        HStack {
            Text("Level")
                .monospacedBody()
            Slider(value: $level, in: 1...100, step: 1, onEditingChanged: {_ in })
//            UIKitStepper(value: $level, step: 1.0, minimumValue: 1.0, maximumValue: 100.0)
            Stepper(value: $level, in: 1.0...100.0, step: 1.0) {
                EmptyView()
            }
            Text("   ")
                .monospacedBody()
                .overlay(
                    Text(PokedexNumberFormat.twoDigit.format(Int(level)))
                        .monospacedBody())
        }
    }

}

private struct StatValueCell: View {

    let title: String
    let value: Int

    var body: some View {
        HStack {
            Text(title)
            Spacer()
            Text("\(value)")
        }
        .monospacedBody()
        .contentShape(Rectangle())
    }
}
