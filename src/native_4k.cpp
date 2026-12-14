// SPDX-License-Identifier: GPL-2.0-or-later

#include "native_4k.h"

#include <array>
#include <fstream>
#include <string>
#include <string_view>
#include <vector>
#include <openssl/sha.h>

#include "common/logging/log.h"
#include "common/path_util.h"
#include "core/emulator_settings.h"

namespace SingStarHost {

namespace {

namespace fs = std::filesystem;

// Ultimate Party: tools/patch-hud-4k.py, eboot.bin plus the UI assets in native-4k.
constexpr std::streamoff EbootSize = 6275060;
constexpr std::string_view OriginalSha256 =
    "7dfb0cdde7cc248b1ec025535bb948b36a2b16b4e47a99676e8a92879d855da9";
constexpr std::string_view PatchedSha256 =
    "25a8ad441c33aab46b8247b77dfc51b769ceb03b0663653aff83f547e64267fd";
constexpr std::string_view SongVideo4KSha256 =
    "2490d6d8c9df4785b554b55687db37c5f5224bacfbf3cba02b10b79a500b760b";

// Celebration: tools/patch-hud-4k-celebration.py, only the render path in eboot.bin.
constexpr std::streamoff CelebrationEbootSize = 8080957;
constexpr std::string_view CelebrationSha256 =
    "114500b56cdf5d55ffcb786fad143c3a816d62d021d951cb2e2e8a1b910ee058";
constexpr std::string_view CelebrationPatchedSha256 =
    "0fab90c087ee3a742a13e596d56341e723fe7b38805515794dedadac6ed43ac3";

fs::path game_root;
fs::path overlay_root;

bool MatchesEboot(const fs::path& path, std::streamoff size, std::string_view expected,
                  std::string_view alternate = {}) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    if (input.tellg() != size) {
        return false;
    }
    std::vector<unsigned char> data(static_cast<size_t>(size));
    input.seekg(0);
    if (!input.read(reinterpret_cast<char*>(data.data()), data.size())) {
        return false;
    }

    std::array<unsigned char, SHA256_DIGEST_LENGTH> digest{};
    if (SHA256(data.data(), data.size(), digest.data()) == nullptr) {
        return false;
    }
    constexpr std::string_view hex = "0123456789abcdef";
    std::array<char, SHA256_DIGEST_LENGTH * 2> actual{};
    for (size_t i = 0; i < digest.size(); ++i) {
        actual[2 * i] = hex[digest[i] >> 4];
        actual[2 * i + 1] = hex[digest[i] & 15];
    }
    const std::string_view hash(actual.data(), actual.size());
    return hash == expected || hash == alternate;
}

bool HasTargetTextures(const fs::path& images, std::string_view suffix) {
    const auto fill = std::string("note_fill_transparent_round") + std::string(suffix) + ".png";
    const auto gradient = std::string("note_gradient_round") + std::string(suffix) + ".png";
    return fs::is_regular_file(images / fill) && fs::is_regular_file(images / gradient);
}

} // namespace

void PrepareNative4K(const fs::path& eboot, const fs::path& host) {
    if (MatchesEboot(eboot, CelebrationEbootSize, CelebrationSha256)) {
        const auto overlay = host.parent_path() / "native-4k-celebration";
        if (!MatchesEboot(overlay / "eboot.bin", CelebrationEbootSize, CelebrationPatchedSha256)) {
            LOG_WARNING(Loader, "Native 4K overlay for Celebration is missing. Run "
                                "tools/patch-hud-4k-celebration.py with the game dump.");
            return;
        }
        game_root = eboot.parent_path();
        overlay_root = overlay;
        return;
    }
    if (!MatchesEboot(eboot, EbootSize, OriginalSha256)) {
        return;
    }

    const auto overlay = host.parent_path() / "native-4k";
    const auto images = overlay / "Data/ui/export/images/performance";
    if (!MatchesEboot(overlay / "eboot.bin", EbootSize, PatchedSha256, SongVideo4KSha256) ||
        !fs::is_regular_file(overlay / "Data/ui/export/json/performance.json") ||
        (!HasTargetTextures(images, "_256") && !HasTargetTextures(images, ""))) {
        LOG_WARNING(Loader, "Native 4K overlay is missing or incomplete. Run build.ps1 with the game dump.");
        return;
    }

    game_root = eboot.parent_path();
    overlay_root = overlay;
}

const fs::path* Native4KOverlay(const fs::path& game) {
    return !overlay_root.empty() && game == game_root ? &overlay_root : nullptr;
}

void ConfigureNative4K(const fs::path& eboot) {
    if (!overlay_root.empty() && eboot == overlay_root / "eboot.bin") {
        EmulatorSettings.SetInternalScreenWidth(3840, true);
        EmulatorSettings.SetInternalScreenHeight(2160, true);
        LOG_INFO(Loader, "Native 4K render path active (3840x2160, {})",
                 Common::FS::PathToUTF8String(overlay_root.filename()));
    }
}

} // namespace SingStarHost
