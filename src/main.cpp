// SPDX-License-Identifier: GPL-2.0-or-later

#include <cstring>
#include <exception>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <string_view>
#include <vector>

#ifdef _WIN32
#include <windows.h>
#elif defined(__APPLE__)
#include <mach-o/dyld.h>
#include <sys/sysctl.h>
#endif

#include "common/key_manager.h"
#include "common/logging/log.h"
#include "common/path_util.h"
#include "core/emulator_settings.h"
#include "core/file_sys/fs.h"
#include "core/file_format/psf.h"
#include "core/ipc/ipc.h"
#include "core/user_settings.h"
#include "emulator.h"
#include "hang_probe.h"
#include "native_4k.h"
#include "song_folders.h"

namespace {

// Command line arguments in the platform's native encoding (UTF-16 on Windows, UTF-8 elsewhere).
using NativeArg = std::basic_string_view<std::filesystem::path::value_type>;
#ifdef _WIN32
#define HOST_ARG(text) L##text
#else
#define HOST_ARG(text) text
#endif

std::filesystem::path HostPath() {
#ifdef _WIN32
    std::wstring name(32768, L'\0');
    const auto length = GetModuleFileNameW(nullptr, name.data(), static_cast<DWORD>(name.size()));
    if (length == 0 || length == name.size()) {
        throw std::runtime_error("Could not find the host executable");
    }
    name.resize(length);
    return std::filesystem::path(name);
#elif defined(__APPLE__)
    uint32_t size = 0;
    _NSGetExecutablePath(nullptr, &size);
    std::string name(size, '\0');
    if (_NSGetExecutablePath(name.data(), &size) != 0) {
        throw std::runtime_error("Could not find the host executable");
    }
    name.resize(std::strlen(name.c_str()));
    return std::filesystem::weakly_canonical(name);
#else
    return std::filesystem::read_symlink("/proc/self/exe");
#endif
}

struct SupportedTitle {
    std::string_view id;
    std::string_view name;
};

// Base games the host starts. Patches tied to one eboot (native 4K overlay, classic scoring,
// smooth scrolling) check its bytes and stay off for the others.
constexpr SupportedTitle SupportedTitles[] = {
    {"CUSA00501", "SingStar Ultimate Party"},
    {"CUSA08824", "SingStar Celebration"},
};

const SupportedTitle* ReadSupportedSfo(const std::filesystem::path& path) {
    std::ifstream input(path, std::ios::binary | std::ios::ate);
    const std::streamoff size = input.tellg();
    if (size < static_cast<std::streamoff>(sizeof(PSFHeader)) || size > 65536) {
        return nullptr;
    }
    std::vector<u8> bytes(static_cast<size_t>(size));
    input.seekg(0);
    if (!input.read(reinterpret_cast<char*>(bytes.data()), size)) {
        return nullptr;
    }

    PSFHeader header{};
    std::memcpy(&header, bytes.data(), sizeof(header));
    const auto keys = static_cast<size_t>(header.key_table_offset);
    const auto data = static_cast<size_t>(header.data_table_offset);
    if (header.magic != PSF_MAGIC || keys < sizeof(header) || keys > data || data > bytes.size() ||
        header.index_table_entries > (keys - sizeof(header)) / sizeof(PSFRawEntry)) {
        return nullptr;
    }

    for (size_t i = 0; i < header.index_table_entries; ++i) {
        PSFRawEntry entry{};
        std::memcpy(&entry, bytes.data() + sizeof(header) + i * sizeof(entry), sizeof(entry));
        const auto key_offset = static_cast<size_t>(entry.key_offset);
        const auto data_offset = static_cast<size_t>(entry.data_offset);
        const auto length = static_cast<size_t>(entry.param_len);
        if (key_offset >= data - keys || data_offset > bytes.size() - data ||
            length > bytes.size() - data - data_offset ||
            !std::memchr(bytes.data() + keys + key_offset, 0, data - keys - key_offset)) {
            return nullptr;
        }
        switch (static_cast<PSFEntryFmt>(entry.param_fmt.Raw())) {
        case PSFEntryFmt::Binary:
            break;
        case PSFEntryFmt::Text:
            if (!std::memchr(bytes.data() + data + data_offset, 0, length)) {
                return nullptr;
            }
            break;
        case PSFEntryFmt::Integer:
            if (length != sizeof(s32)) {
                return nullptr;
            }
            break;
        default:
            return nullptr;
        }
    }

    PSF info;
    if (!info.Open(bytes) || info.GetString("APP_VER") != "01.00" ||
        info.GetString("CATEGORY") != "gd") {
        return nullptr;
    }
    const auto id = info.GetString("TITLE_ID");
    for (const auto& title : SupportedTitles) {
        if (id == title.id) {
            return &title;
        }
    }
    return nullptr;
}

// Copies the virtual song pack to a file, to check it with port/tools/psarc.py.
int WriteSongPack(const std::filesystem::path& game, const std::filesystem::path& target) {
    auto* mnt = Common::Singleton<Core::FileSys::MntPoints>::Instance();
    mnt->Mount(game, "/app0", true);
    for (const auto& line : SingStarHost::SongFolderReport()) {
        std::cout << "  " << line << '\n';
    }
    const auto name = SingStarHost::SongFolderPackName();
    auto file = name.empty() ? nullptr : mnt->Open("/app0/" + name);
    if (!file) {
        std::cerr << "No song pack built from the song folders.\n";
        return 1;
    }
    std::ofstream output(target, std::ios::binary);
    std::vector<char> buffer(8 << 20);
    u64 total = 0;
    for (s64 got; (got = file->Read(buffer.data(), buffer.size())) > 0; total += got) {
        output.write(buffer.data(), got);
    }
    if (!output || total != file->Size()) {
        std::cerr << "Could not write " << Common::FS::PathToUTF8String(target) << '\n';
        return 1;
    }
    std::cout << "/app0/" << name << " (" << total << " bytes) written to "
              << Common::FS::PathToUTF8String(target) << '\n';
    return 0;
}

int Usage() {
    std::cerr << "Usage: SingStarUltimateParty [--songs <song folder>] <extracted game directory>\n"
                 "       SingStarUltimateParty --check-dump <extracted game directory>\n"
                 "       SingStarUltimateParty [--songs <song folder>] --write-song-pack <file> "
                 "<extracted game directory>\n";
    return 2;
}

int Run(int argc, const std::filesystem::path::value_type* const* argv);

} // namespace

#ifdef _WIN32
int wmain(int argc, wchar_t* argv[]) {
    SetConsoleOutputCP(CP_UTF8);
    return Run(argc, argv);
}
#else
int main(int argc, char* argv[]) {
#if defined(__APPLE__)
    // The PS4 code runs natively as x86-64, so the macOS host is an x86-64 build under Rosetta 2.
    // KosmicKrisp, the Vulkan driver on macOS, only supports Apple Silicon.
    int translated = 0;
    size_t translated_size = sizeof(translated);
    sysctlbyname("sysctl.proc_translated", &translated, &translated_size, nullptr, 0);
    if (translated != 1) {
        std::cerr << "This build needs an Apple Silicon Mac (x86-64 under Rosetta 2).\n";
        return 2;
    }
#endif
    return Run(argc, argv);
}
#endif

namespace {

int Run(int argc, const std::filesystem::path::value_type* const* argv) {
    bool check_dump = false;
    std::filesystem::path songs;
    std::filesystem::path song_pack_target;
    std::filesystem::path game_arg;
    for (int i = 1; i < argc; ++i) {
        const NativeArg arg = argv[i];
        if (arg == HOST_ARG("--check-dump")) {
            check_dump = true;
        } else if (arg == HOST_ARG("--songs") && i + 1 < argc) {
            songs = std::filesystem::absolute(argv[++i]);
        } else if (arg == HOST_ARG("--write-song-pack") && i + 1 < argc) {
            song_pack_target = std::filesystem::absolute(argv[++i]);
        } else if (game_arg.empty() && !arg.starts_with(HOST_ARG("--"))) {
            game_arg = argv[i];
        } else {
            return Usage();
        }
    }
    if (game_arg.empty() || (check_dump && (!songs.empty() || !song_pack_target.empty()))) {
        return Usage();
    }

    try {
        const auto game = std::filesystem::absolute(game_arg);
        const auto eboot = game / "eboot.bin";
        const auto host = HostPath();
        // Song folders: --songs, otherwise a "songs" folder next to the executable.
        if (songs.empty() && !check_dump && std::filesystem::is_directory(host.parent_path() / "songs")) {
            songs = host.parent_path() / "songs";
        }
        if (!songs.empty() && !std::filesystem::is_directory(songs)) {
            std::cerr << "Song folder not found: " << Common::FS::PathToUTF8String(songs) << '\n';
            return 2;
        }
        const auto* title = ReadSupportedSfo(game / "sce_sys" / "param.sfo");
        if (title == nullptr) {
            std::cerr << "Expected an extracted CUSA00501 or CUSA08824 01.00 base game "
                         "(invalid param.sfo).\n";
            return 2;
        }
        std::vector<const char*> required{"eboot.bin", "sce_module/libc.prx",
                                          "sce_module/libSceFios2.prx", "sce_module/libSceFace.prx"};
        // The songs come from Pack0.psarc, or from the song folders when the game has no pack.
        if (songs.empty()) {
            required.push_back("Pack0.psarc");
        }
        for (const auto* file : required) {
            const auto path = game / file;
            if (!std::filesystem::is_regular_file(path) || std::filesystem::file_size(path) == 0) {
                std::cerr << "Missing or empty game file: " << file << '\n';
                return 2;
            }
        }
        std::cout << title->name << ' ' << title->id << " 01.00 dump verified.\n";
        if (check_dump) {
            return 0;
        }
        if (!songs.empty()) {
            SingStarHost::ConfigureSongFolders(game, songs, title->id);
            std::cout << "Song folders: " << Common::FS::PathToUTF8String(songs) << '\n';
        }

        Common::Log::Setup("singstar-host.log");
        if (!song_pack_target.empty()) {
            if (songs.empty()) {
                std::cerr << "--write-song-pack needs a song folder.\n";
                return 2;
            }
            return WriteSongPack(game, song_pack_target);
        }
        SingStarHost::HangProbe::Start(std::filesystem::current_path() / "hang-probe.txt");
        IPC::Instance().Init();
        KeyManager::GetInstance()->LoadFromFile();
        EmulatorSettings.Load();
        UserSettings.Load();

        SingStarHost::PrepareNative4K(eboot, host);
        static const auto executable = Common::FS::PathToUTF8String(host);
        auto* runtime = Common::Singleton<Core::Emulator>::Instance();
        runtime->executableName = executable.c_str();
        runtime->Run(eboot, {}, {}, {}, {}, true);
        return 0;
    } catch (const std::exception& error) {
        std::cerr << error.what() << '\n';
        return 1;
    }
}

} // namespace
