// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

namespace SingStarHost {

// Completes the classic SingStar scoring (SingScoringProcessor) of CUSA00501 01.00: adds the line
// bonus and the running maximum the live score display needs. Call after the eboot is loaded.
void InstallClassicScoring();

} // namespace SingStarHost
