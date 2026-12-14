// SPDX-License-Identifier: GPL-2.0-or-later

#include "cadence_probe.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>
#include <fmt/format.h>

#include "common/logging/log.h"
#include "common/singleton.h"
#include "common/thread.h"
#include "core/linker.h"
#include "core/module.h"

namespace SingStarHost::CadenceProbe {
namespace {

using Clock = std::chrono::steady_clock;

constexpr size_t ChainDepth = 3;
constexpr size_t ScanSlots = 64;
constexpr size_t MaxLines = 80;
constexpr u32 MinCalls = 5;
// The analysis loads eboot.bin at this base, so logged eboot addresses match the Ghidra project.
constexpr u64 AnalysisImageBase = 0x01000000;
constexpr auto Window = std::chrono::seconds(1);
constexpr auto Forget = std::chrono::seconds(5);

struct ModuleRange {
    std::string name;
    u64 base;
    u64 end;
};

struct Key {
    const char* source;
    std::array<u64, ChainDepth> chain;
    u64 keyed;

    bool operator==(const Key&) const = default;
};

struct KeyHash {
    size_t operator()(const Key& key) const noexcept {
        size_t hash = std::hash<const void*>{}(key.source);
        for (const u64 address : key.chain) {
            hash = hash * 31 + std::hash<u64>{}(address);
        }
        return hash * 31 + std::hash<u64>{}(key.keyed);
    }
};

struct Stats {
    u32 count = 0;
    std::array<u32, 4> gaps{};
    double gap_min_ms = 0.0;
    double gap_max_ms = 0.0;
    double gap_sum_ms = 0.0;
    u32 gap_count = 0;
    Clock::time_point last{};
    std::string thread;
};

std::mutex g_lock;
std::unordered_map<Key, Stats, KeyHash> g_stats;
std::vector<ModuleRange> g_modules;
Clock::time_point g_window_start{};

void RefreshModules() {
    g_modules.clear();
    auto* linker = Common::Singleton<Core::Linker>::Instance();
    for (s32 index = 0;; ++index) {
        auto* module = linker->GetModule(index);
        if (module == nullptr) {
            break;
        }
        const u64 base = module->GetBaseAddress();
        g_modules.push_back({module->name, base, base + module->aligned_base_size});
    }
}

const ModuleRange* FindModule(u64 address) {
    for (const auto& module : g_modules) {
        if (address >= module.base && address < module.end) {
            return &module;
        }
    }
    return nullptr;
}

std::array<u64, ChainDepth> FindGuestChain(const void* return_slot) {
    std::array<u64, ChainDepth> chain{};
    const auto* slots = static_cast<const u64*>(return_slot);
    size_t found = 0;
    for (size_t slot = 0; slot < ScanSlots && found < ChainDepth; ++slot) {
        if (FindModule(slots[slot]) != nullptr) {
            chain[found++] = slots[slot];
        }
    }
    return chain;
}

std::string Describe(u64 address) {
    if (address == 0) {
        return "-";
    }
    const auto* module = FindModule(address);
    if (module == nullptr) {
        return fmt::format("{:#x}", address);
    }
    if (module->name == "eboot.bin") {
        return fmt::format("{:#010x}", AnalysisImageBase + address - module->base);
    }
    return fmt::format("{}+{:#x}", module->name, address - module->base);
}

void Flush(Clock::time_point now) {
    std::vector<std::pair<const Key*, Stats*>> active;
    for (auto& [key, stats] : g_stats) {
        if (stats.count >= MinCalls) {
            active.emplace_back(&key, &stats);
        }
    }
    std::ranges::sort(active, [](const auto& a, const auto& b) {
        return a.second->count > b.second->count;
    });
    if (active.size() > MaxLines) {
        active.resize(MaxLines);
    }

    LOG_INFO(Debug, "Cadence window {:.2f}s, {} active call sites",
             std::chrono::duration<double>(now - g_window_start).count(), active.size());
    for (const auto& [key, stats] : active) {
        std::string where;
        if (key->chain[0] != 0) {
            where = fmt::format("{} < {} < {}", Describe(key->chain[0]), Describe(key->chain[1]),
                                Describe(key->chain[2]));
        } else {
            where = fmt::format("key {:#x}", key->keyed);
        }
        const double mean = stats->gap_count == 0 ? 0.0 : stats->gap_sum_ms / stats->gap_count;
        LOG_INFO(Debug,
                 "Cadence {} [{}] n={} gaps <12/12-22/22-40/40+ms={}/{}/{}/{} "
                 "gap={:.1f}-{:.1f}ms mean={:.1f}ms thread={}",
                 key->source, where, stats->count, stats->gaps[0], stats->gaps[1], stats->gaps[2],
                 stats->gaps[3], stats->gap_min_ms, stats->gap_max_ms, mean, stats->thread);
    }

    for (auto it = g_stats.begin(); it != g_stats.end();) {
        if (now - it->second.last > Forget) {
            it = g_stats.erase(it);
            continue;
        }
        auto& stats = it->second;
        stats.count = 0;
        stats.gaps = {};
        stats.gap_min_ms = stats.gap_max_ms = stats.gap_sum_ms = 0.0;
        stats.gap_count = 0;
        ++it;
    }
    g_window_start = now;
    RefreshModules();
}

void Record(const Key& key, Clock::time_point now) {
    auto& stats = g_stats[key];
    if (stats.last != Clock::time_point{}) {
        const double gap = std::chrono::duration<double, std::milli>(now - stats.last).count();
        stats.gap_min_ms = stats.gap_count == 0 ? gap : std::min(stats.gap_min_ms, gap);
        stats.gap_max_ms = std::max(stats.gap_max_ms, gap);
        stats.gap_sum_ms += gap;
        ++stats.gap_count;
        ++stats.gaps[gap < 12.0 ? 0 : gap < 22.0 ? 1 : gap < 40.0 ? 2 : 3];
    }
    stats.last = now;
    ++stats.count;
    if (stats.thread.empty()) {
        stats.thread = Common::GetCurrentThreadName();
    }

    if (g_window_start == Clock::time_point{}) {
        g_window_start = now;
    } else if (now - g_window_start >= Window) {
        Flush(now);
    }
}

} // namespace

void NoteGuestCall(const char* source, const void* return_slot) {
    const auto now = Clock::now();
    std::scoped_lock lock{g_lock};
    if (g_modules.empty()) {
        RefreshModules();
    }
    Record({source, FindGuestChain(return_slot), 0}, now);
}

void NoteKeyed(const char* source, u64 key) {
    const auto now = Clock::now();
    std::scoped_lock lock{g_lock};
    Record({source, {}, key}, now);
}

} // namespace SingStarHost::CadenceProbe
