// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <filesystem>

namespace SingStarHost {

void PrepareNative4K(const std::filesystem::path& eboot, const std::filesystem::path& host);
const std::filesystem::path* Native4KOverlay(const std::filesystem::path& game);
void ConfigureNative4K(const std::filesystem::path& eboot);

} // namespace SingStarHost
