// SPDX-License-Identifier: GPL-2.0-or-later

#include "classic_scoring.h"
#include "smooth_scroll.h"

#include <algorithm>
#include <array>
#include <cstring>
#include <mutex>
#include <unordered_map>

#ifdef _WIN32
#include <windows.h>
#else
#include <cerrno>
#include <sys/mman.h>
#include <unistd.h>
#endif

#include "common/logging/log.h"
#include "common/singleton.h"
#include "common/types.h"
#include "core/linker.h"
#include "core/module.h"

// CUSA00501 01.00 still contains the classic scoring processor of the earlier SingStar games
// (Common/Game/Sequencer/SingScoringProcessor.cpp, specification SingScoringProcessor_0Spec.xml).
// A song is worth 10000 points: every golden note is worth BonusNoteValue (50), NotePercentage
// (80 %) of the rest goes to the notes and SentencePercentage (20 %) to the line bonus. Each
// sample of a note scores PerfectScore, MidScore or PoorScore against the per-difficulty error
// limits.
//
// The processor stopped being maintained when the game switched to SingNextScoringProcessor and
// the score record grew. It still counts the lines that earn the bonus, but never writes the bonus
// into the record, and it leaves +0x60 at zero. The performance screen only refreshes the live
// score and picks the per-note feedback from (score change) / (change of +0x60), so the live score
// stayed at 0 and the result lacked the line bonus. The result screen scales its bars and picks the
// rank from +0x54 + +0x58 + +0x5c, where the processor left internal sample counts. This hook fills
// these fields before the record reaches the stream. Addresses are those of the Ghidra project
// (image base 0x01000000).

namespace SingStarHost {
namespace {

constexpr u64 AnalysisImageBase = 0x01000000;
constexpr u64 StreamPushAddress = 0x01435090; // appends a record to SingScoreStream
// Unused page tail behind the end of the code segment (0x015a2b54).
constexpr u64 ThunkAddress = 0x015a2c00;
constexpr size_t ThunkStride = 32;

// SingScoringProcessor object (0x120 bytes).
constexpr u32 MelodyStatistics = 0x48;   // SingMelodyStatisticsStream
constexpr u32 LinePerfect = 0x78;        // perfect samples of the current line so far
constexpr u32 LineMid = 0x7c;            // mid samples of the current line so far
constexpr u32 LineSamples = 0x80;        // samples of the current line so far
constexpr u32 ScoredLines = 0xa0;        // lines that count towards the line bonus
constexpr u32 BonusLines = 0xa4;         // lines that earned the line bonus
constexpr u32 RatedLines = 0xac;         // lines rated so far
constexpr u32 PerfectScore = 0xe4;       // specification
constexpr u32 MidScore = 0xe8;           // specification
constexpr u32 BonusNoteValue = 0xf0;     // specification
constexpr u32 Granularity = 0x100;       // specification
constexpr u32 NotePool = 0x104;          // points for sung notes
constexpr u32 RapPool = 0x108;           // points for rap notes (the processor never awards them)
constexpr u32 LinePool = 0x10c;          // points for the line bonus
constexpr u32 NoteUnitsTotal = 0x114;    // PerfectScore * sung samples of the song
constexpr u32 GoldenNotes = 0x68;        // in the melody statistics

// SingScoreStream record (0x70 bytes). The live score and the result add +0x04..+0x20 and +0x48;
// the result's maximum ("maxtotal") is +0x54 + +0x58 + +0x5c.
constexpr u32 RecordTime = 0x00;
constexpr u32 RecordNotes = 0x04;        // the classic processor's note score
constexpr u32 RecordPerfectNotes = 0x04; // result breakdown: perfect notes
constexpr u32 RecordGoodNotes = 0x08;    // result breakdown: good notes (+0x08..+0x14)
constexpr u32 RecordLineBonus = 0x0c;
constexpr u32 RecordGolden = 0x48;
constexpr u32 RecordSungPool = 0x54;     // the classic processor left PerfectScore * samples here
constexpr u32 RecordRapPool = 0x58;
constexpr u32 RecordGoldenPool = 0x5c;
constexpr u32 RecordMaximum = 0x60;      // points that were reachable so far

enum Site : s32 { Sample = 0, LineEnd = 1, SongStart = 2 };

struct CallSite {
    u64 address;
    std::array<u8, 3> load_object; // mov rdx, <register holding the processor>
    Site site;
};

constexpr std::array<CallSite, 3> CallSites{{
    {0x01046454, {0x4C, 0x89, 0xEA}, Sample},    // mov rdx, r13
    {0x01046586, {0x4C, 0x89, 0xEA}, LineEnd},   // mov rdx, r13
    {0x01046072, {0x48, 0x89, 0xDA}, SongStart}, // mov rdx, rbx
}};

using StreamPush = void(PS4_SYSV_ABI*)(void* stream, const void* record);
StreamPush g_stream_push = nullptr;

s32 Get(const u8* base, u32 offset) {
    s32 value;
    std::memcpy(&value, base + offset, sizeof(value));
    return value;
}

void Set(u8* base, u32 offset, s32 value) {
    std::memcpy(base + offset, &value, sizeof(value));
}

// Same rounding as the game's note score: granularity * floor(pool * units / (total * granularity)).
s32 Share(s32 pool, s64 units, s64 total, s32 granularity) {
    if (total <= 0 || granularity <= 0) {
        return 0;
    }
    return granularity * static_cast<s32>(pool * units / (total * granularity));
}

// Samples of the finished lines of one processor. The game clears its per-line counts after the
// record at the end of each line.
struct Totals {
    s64 samples = 0;
    s64 perfect = 0;
    s64 mid = 0;
};

std::mutex g_totals_lock;
std::unordered_map<const u8*, Totals> g_totals;

PS4_SYSV_ABI void PushClassicRecord(void* stream, u8* record, u8* processor, s32 site) {
    Totals before;
    {
        std::scoped_lock lock{g_totals_lock};
        auto& totals = g_totals[processor];
        if (site == SongStart) {
            totals = {};
        }
        before = totals;
    }
    const bool in_line = site != SongStart;
    const s64 samples = before.samples + (in_line ? Get(processor, LineSamples) : 0);
    const s64 perfect = before.perfect + (in_line ? Get(processor, LinePerfect) : 0);
    const s64 mid = before.mid + (in_line ? Get(processor, LineMid) : 0);

    const s32 granularity = Get(processor, Granularity);
    const s32 lines = Get(processor, ScoredLines);
    const s32 line_pool = Get(processor, LinePool);
    const s32 line_bonus = Share(line_pool, Get(processor, BonusLines), lines, granularity);
    const s32 line_maximum =
        Share(line_pool, std::min(Get(processor, RatedLines), lines), lines, granularity);

    const s32 note_pool = Get(processor, NotePool);
    const s32 note_maximum =
        std::min(note_pool, Share(note_pool, samples * Get(processor, PerfectScore),
                                  Get(processor, NoteUnitsTotal), granularity));

    const auto* statistics = *reinterpret_cast<u8* const*>(processor + MelodyStatistics);
    const s32 golden_pool =
        statistics ? Get(statistics, GoldenNotes) * Get(processor, BonusNoteValue) : 0;

    // The result breakdown shows +0x04 as perfect notes and +0x08..+0x14 as good notes.
    const s32 notes = Get(record, RecordNotes);
    const s64 perfect_units = perfect * Get(processor, PerfectScore);
    const s64 mid_units = mid * Get(processor, MidScore);
    const s32 perfect_notes =
        perfect_units + mid_units > 0
            ? static_cast<s32>(notes * perfect_units / (perfect_units + mid_units))
            : notes;
    Set(record, RecordPerfectNotes, perfect_notes);
    Set(record, RecordGoodNotes, notes - perfect_notes);
    Set(record, RecordLineBonus, line_bonus);

    // Missed golden notes are not tracked, so only the earned golden points count as reachable.
    const s32 golden = Get(record, RecordGolden);
    Set(record, RecordMaximum, note_maximum + line_maximum + golden);

    // The result bar and the rank use the sum of these as the song's maximum (10000).
    Set(record, RecordSungPool, note_pool + line_pool);
    Set(record, RecordRapPool, Get(processor, RapPool));
    Set(record, RecordGoldenPool, golden_pool);

    if (site == LineEnd) {
        float time;
        std::memcpy(&time, record + RecordTime, sizeof(time));
        LOG_INFO(Loader,
                 "ClassicScore {:.2f}s: total {} of {} = notes {} (perfect {}, good {}) + line bonus "
                 "{} ({}/{} lines) + golden {}; reachable {}; samples {}/{} ({} perfect, {} mid)",
                 time, notes + line_bonus + golden,
                 note_pool + line_pool + Get(processor, RapPool) + golden_pool, notes,
                 perfect_notes, notes - perfect_notes, line_bonus, Get(processor, BonusLines),
                 lines, golden, note_maximum + line_maximum + golden, samples,
                 Get(processor, NoteUnitsTotal) / std::max(Get(processor, PerfectScore), 1),
                 perfect, mid);
        std::scoped_lock lock{g_totals_lock};
        g_totals[processor] = {samples, perfect, mid};
    }

    g_stream_push(stream, record);
}

bool WriteCode(u64 address, const void* data, size_t size) {
    auto* code = reinterpret_cast<void*>(address);
#ifdef _WIN32
    DWORD protection;
    if (!VirtualProtect(code, size, PAGE_EXECUTE_READWRITE, &protection)) {
        LOG_WARNING(Loader, "Classic scoring: cannot write code at {:#x} ({})", address,
                    GetLastError());
        return false;
    }
    std::memcpy(code, data, size);
    VirtualProtect(code, size, protection, &protection);
    FlushInstructionCache(GetCurrentProcess(), code, size);
#else
    // The patched bytes lie in the eboot's code segment, which is mapped read and execute.
    const auto page = static_cast<u64>(sysconf(_SC_PAGESIZE));
    const auto first = address & ~(page - 1);
    const auto length = ((address + size + page - 1) & ~(page - 1)) - first;
    auto* pages = reinterpret_cast<void*>(first);
    if (mprotect(pages, length, PROT_READ | PROT_WRITE | PROT_EXEC) != 0) {
        LOG_WARNING(Loader, "Classic scoring: cannot write code at {:#x} (errno {})", address,
                    errno);
        return false;
    }
    std::memcpy(code, data, size);
    mprotect(pages, length, PROT_READ | PROT_EXEC);
    __builtin___clear_cache(static_cast<char*>(code), static_cast<char*>(code) + size);
#endif
    return true;
}

#include "smooth_scroll.inl"

Core::Module* FindEboot() {
    auto* linker = Common::Singleton<Core::Linker>::Instance();
    for (s32 index = 0;; ++index) {
        auto* module = linker->GetModule(index);
        if (module == nullptr) {
            return nullptr;
        }
        if (module->name == "eboot.bin") {
            return module;
        }
    }
}

} // namespace

void InstallClassicScoring() {
    auto* eboot = FindEboot();
    if (eboot == nullptr) {
        LOG_WARNING(Loader, "Classic scoring: eboot.bin is not loaded");
        return;
    }
    if (InstallShelfScroll(*eboot)) {
        LOG_INFO(Loader, "GridWidget: smooth scrolling active (250 ms)");
    } else {
        LOG_WARNING(Loader, "GridWidget: unsupported layout, using original scrolling");
    }
    const u64 base = eboot->GetBaseAddress();
    const auto guest = [base](u64 address) { return base + address - AnalysisImageBase; };
    const u64 push = guest(StreamPushAddress);
    const u64 thunks = guest(ThunkAddress);
    if (ThunkAddress + CallSites.size() * ThunkStride - AnalysisImageBase > eboot->aligned_base_size) {
        LOG_WARNING(Loader, "Classic scoring: eboot.bin is smaller than expected");
        return;
    }

    // Only patch the code this hook was written for: each site must call the stream push and the
    // thunk area must still be empty.
    for (const auto& call : CallSites) {
        const auto* code = reinterpret_cast<const u8*>(guest(call.address));
        s32 offset;
        std::memcpy(&offset, code + 1, sizeof(offset));
        if (code[0] != 0xE8 || guest(call.address) + 5 + offset != push) {
            LOG_WARNING(Loader, "Classic scoring: unexpected code at {:#x}, not installed",
                        call.address);
            return;
        }
    }
    const auto* thunk_bytes = reinterpret_cast<const u8*>(thunks);
    if (std::any_of(thunk_bytes, thunk_bytes + CallSites.size() * ThunkStride,
                    [](u8 byte) { return byte != 0; })) {
        LOG_WARNING(Loader, "Classic scoring: thunk area is in use, not installed");
        return;
    }

    g_stream_push = reinterpret_cast<StreamPush>(push);
    const u64 target = reinterpret_cast<u64>(&PushClassicRecord);
    std::array<u8, CallSites.size() * ThunkStride> thunk_code{};
    for (size_t index = 0; index < CallSites.size(); ++index) {
        // mov rdx, <processor>; mov ecx, <site>; jmp qword ptr [rip]; dq PushClassicRecord
        auto* thunk = thunk_code.data() + index * ThunkStride;
        std::memcpy(thunk, CallSites[index].load_object.data(), 3);
        thunk[3] = 0xB9;
        const s32 site = CallSites[index].site;
        std::memcpy(thunk + 4, &site, sizeof(site));
        constexpr std::array<u8, 6> jump{0xFF, 0x25, 0x00, 0x00, 0x00, 0x00};
        std::memcpy(thunk + 8, jump.data(), jump.size());
        std::memcpy(thunk + 14, &target, sizeof(target));
    }
    // The thunks go in first, so no call site can reach an empty thunk.
    if (!WriteCode(thunks, thunk_code.data(), thunk_code.size())) {
        return;
    }
    for (size_t index = 0; index < CallSites.size(); ++index) {
        const u64 site = guest(CallSites[index].address);
        const s32 offset = static_cast<s32>(thunks + index * ThunkStride - (site + 5));
        if (!WriteCode(site + 1, &offset, sizeof(offset))) {
            return;
        }
    }
    LOG_INFO(Loader, "Classic scoring: line bonus and live score hook installed");
}

} // namespace SingStarHost
