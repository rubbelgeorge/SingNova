// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <filesystem>
#include <memory>
#include <string>
#include <string_view>
#include <vector>

namespace Core::FileSys {
class IBackend;
}

namespace SingStarHost {

// Converted song folders (song.json, melody_1.xml and the media files) are served to the game as
// one extra, virtual PackN.psarc in /app0. Every folder below the song folder that holds a
// song.json counts, whatever its name and depth (songs/build/<id>/, songs/Artist - Title/, ...). N is the first pack index
// the game folder and its overlays do not have, so the game mounts it after every real pack. Its
// catalog is the catalog of the last real pack plus the folder songs. Without a real pack it is
// Pack0 with a catalog of the folder songs only, whose config.xml and credits.xml belong to
// title_id (CUSA00501 Ultimate Party, CUSA08824 Celebration).
void ConfigureSongFolders(const std::filesystem::path& game, const std::filesystem::path& songs,
                          std::string_view title_id);

// Called while /app0 is mounted, with the backend stack below. Returns the backend that serves
// the virtual pack, or nullptr when no song folder is configured for this game folder.
std::shared_ptr<Core::FileSys::IBackend> SongFolderBackend(
    const std::filesystem::path& host_folder,
    const std::vector<std::shared_ptr<Core::FileSys::IBackend>>& lower);

// Name of the virtual pack in /app0 (built on first use), empty when there is none.
std::string SongFolderPackName();

// What the song folders contributed: one line per song, skipped songs with the reason.
std::vector<std::string> SongFolderReport();

} // namespace SingStarHost
