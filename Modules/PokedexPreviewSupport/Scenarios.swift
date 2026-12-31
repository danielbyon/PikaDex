import SwiftUI

#if DEBUG
  #Preview("Fire and Flying") { CheckerFixture.fireFlying.screen }
  #Preview("Water and Ground") { CheckerFixture.waterGround.screen.preferredColorScheme(.dark) }
  #Preview("Gastrodon forms") { CheckerFixture.waterGround.results }
  #Preview("Black rules") { CheckerFixture.earlierGeneration.screen }
  #Preview("Equal types") { CheckerFixture.equalTypes.results }
  #Preview("Loading") { CheckerFixture.loading.results }
  #Preview("Initial failure") { CheckerFixture.initialFailure.results }
  #Preview("Retained results") { CheckerFixture.retainedFailure.results }
  #Preview("Large grid") { CheckerFixture.waterGround.screen.dynamicTypeSize(.accessibility1) }
  #Preview("Destination failure") { CheckerFixture.destinationFailure.screen }
#endif
