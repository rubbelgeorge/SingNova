// SPDX-License-Identifier: GPL-2.0-or-later

#include "hang_probe.h"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <fstream>
#include <mutex>
#include <set>
#include <sstream>
#include <string>
#include <thread>
#include <vector>

#ifdef _WIN32
#include <windows.h>
#elif defined(__APPLE__)
#include <mach/mach.h>
#include <mach/mach_vm.h>
#include <pthread.h>
#else
#include <sys/syscall.h>
#include <sys/uio.h>
#include <unistd.h>
#endif

#include "common/singleton.h"
#include "core/libraries/kernel/threads/pthread.h"
#include "core/linker.h"
#include "core/module.h"

namespace SingStarHost::HangProbe {
namespace {

using Clock = std::chrono::steady_clock;

#ifdef _WIN32
using HostTid = DWORD;
#else
using HostTid = unsigned long;
#endif

HostTid CurrentHostTid() {
#ifdef _WIN32
    return GetCurrentThreadId();
#elif defined(__APPLE__)
    uint64_t id = 0;
    pthread_threadid_np(nullptr, &id);
    return static_cast<HostTid>(id);
#else
    return static_cast<HostTid>(syscall(SYS_gettid));
#endif
}

unsigned long long UptimeMs() {
#ifdef _WIN32
    return GetTickCount64();
#else
    return static_cast<unsigned long long>(
        std::chrono::duration_cast<std::chrono::milliseconds>(Clock::now().time_since_epoch())
            .count());
#endif
}

constexpr auto ReportThreshold = std::chrono::seconds(3);
constexpr auto ReportInterval = std::chrono::seconds(2);
constexpr size_t StackScanBytes = 64 * 1024;
constexpr size_t MaxFrames = 24;

struct ThreadSlot {
    std::mutex lock;
    bool active = false;
    const char* kind = "";
    const void* object = nullptr;
    std::string name;
    std::string thread_name;
    HostTid host_tid = 0;
    int guest_tid = 0;
    uintptr_t stack_pointer = 0;
    Clock::time_point since{};
};

std::mutex g_slots_lock;
std::vector<ThreadSlot*> g_slots;
std::atomic_bool g_started{false};
thread_local ThreadSlot* t_slot = nullptr;
thread_local int t_depth = 0;

ThreadSlot* CurrentSlot() {
    if (t_slot == nullptr) {
        t_slot = new ThreadSlot{};
        t_slot->host_tid = CurrentHostTid();
        std::scoped_lock lk{g_slots_lock};
        g_slots.push_back(t_slot);
    }
    return t_slot;
}

bool Readable(uintptr_t address, size_t size) {
#ifdef _WIN32
    MEMORY_BASIC_INFORMATION info{};
    if (VirtualQuery(reinterpret_cast<const void*>(address), &info, sizeof(info)) == 0) {
        return false;
    }
    if (info.State != MEM_COMMIT || (info.Protect & (PAGE_NOACCESS | PAGE_GUARD)) != 0) {
        return false;
    }
    const auto end = reinterpret_cast<uintptr_t>(info.BaseAddress) + info.RegionSize;
    return address + size <= end;
#else
    // Probe by copying: the kernel reports unmapped or unreadable memory instead of faulting.
    std::vector<u8> buffer(size);
#if defined(__APPLE__)
    mach_vm_size_t copied = 0;
    return mach_vm_read_overwrite(mach_task_self(), address, size,
                                  reinterpret_cast<mach_vm_address_t>(buffer.data()),
                                  &copied) == KERN_SUCCESS &&
           copied == size;
#else
    iovec local{buffer.data(), size};
    iovec remote{reinterpret_cast<void*>(address), size};
    return process_vm_readv(getpid(), &local, 1, &remote, 1, 0) == static_cast<ssize_t>(size);
#endif
#endif
}

// A return address follows a call instruction: E8 rel32, FF /2 with various operand sizes.
bool LooksLikeReturnAddress(uintptr_t value) {
    if (!Readable(value - 7, 7)) {
        return false;
    }
    const auto* code = reinterpret_cast<const u8*>(value);
    if (code[-5] == 0xE8) {
        return true;
    }
    for (int length : {2, 3, 4, 6, 7}) {
        if (code[-length] == 0xFF && ((code[-length + 1] >> 3) & 7) == 2) {
            return true;
        }
        if (length >= 3 && (code[-length] & 0xF0) == 0x40 && code[-length + 1] == 0xFF &&
            ((code[-length + 2] >> 3) & 7) == 2) {
            return true;
        }
    }
    return false;
}

void ScanGuestStack(std::ostream& out, uintptr_t stack_pointer) {
    MEMORY_BASIC_INFORMATION info{};
    if (stack_pointer == 0 ||
        VirtualQuery(reinterpret_cast<const void*>(stack_pointer), &info, sizeof(info)) == 0) {
        out << "    (stack not readable)\n";
        return;
    }
    const auto region_end = reinterpret_cast<uintptr_t>(info.BaseAddress) + info.RegionSize;
    const auto end = std::min(region_end, stack_pointer + StackScanBytes);
    auto* linker = Common::Singleton<Core::Linker>::Instance();
    size_t frames = 0;
    for (uintptr_t at = stack_pointer & ~uintptr_t{7}; at + 8 <= end && frames < MaxFrames;
         at += 8) {
        const auto value = *reinterpret_cast<const volatile uintptr_t*>(at);
        if (value < 0x10000) {
            continue;
        }
        auto* module = linker->FindByAddress(value);
        if (module == nullptr || !LooksLikeReturnAddress(value)) {
            continue;
        }
        char line[256];
        std::snprintf(line, sizeof(line), "    [sp+0x%05llx] %s+0x%llx (0x%llx)\n",
                      static_cast<unsigned long long>(at - stack_pointer), module->name.c_str(),
                      static_cast<unsigned long long>(value - module->GetBaseAddress()),
                      static_cast<unsigned long long>(value));
        out << line;
        ++frames;
    }
    if (frames == 0) {
        out << "    (no guest return addresses found)\n";
    }
}

void WriteReport(const std::filesystem::path& report_file) {
    struct Entry {
        const char* kind;
        const void* object;
        std::string name;
        std::string thread_name;
        HostTid host_tid;
        int guest_tid;
        uintptr_t stack_pointer;
        Clock::duration waited;
    };
    std::vector<Entry> entries;
    const auto now = Clock::now();
    {
        std::scoped_lock lk{g_slots_lock};
        // Guest threads register their first slot only after the emulator created the linker.
        // Touching the linker earlier would construct it before the game's ELF info is loaded.
        if (g_slots.empty()) {
            return;
        }
        for (auto* slot : g_slots) {
            std::scoped_lock slot_lock{slot->lock};
            if (!slot->active || now - slot->since < ReportThreshold) {
                continue;
            }
            entries.push_back({slot->kind, slot->object, slot->name, slot->thread_name,
                               slot->host_tid, slot->guest_tid, slot->stack_pointer,
                               now - slot->since});
        }
    }
    std::sort(entries.begin(), entries.end(),
              [](const Entry& a, const Entry& b) { return a.waited > b.waited; });

    std::ostringstream out;
    out << "SingStar hang probe, waits longer than "
        << std::chrono::duration_cast<std::chrono::seconds>(ReportThreshold).count()
        << " s, uptime snapshot " << UptimeMs() << " ms\n";
    std::set<const void*> objects;
    for (const auto& entry : entries) {
        char line[512];
        std::snprintf(line, sizeof(line),
                      "\n[%s] guest tid %d, host tid %lu, waiting %.1f s on %s %p \"%s\"\n",
                      entry.thread_name.c_str(), entry.guest_tid, entry.host_tid,
                      std::chrono::duration<double>(entry.waited).count(), entry.kind,
                      entry.object, entry.name.c_str());
        out << line;
        ScanGuestStack(out, entry.stack_pointer);
        objects.insert(entry.object);
    }
    if (entries.empty()) {
        out << "\nNo guest thread is in a long kernel wait.\n";
    }

    out << "\nModules:\n";
    auto* linker = Common::Singleton<Core::Linker>::Instance();
    for (s32 index = 0;; ++index) {
        auto* module = linker->GetModule(index);
        if (module == nullptr) {
            break;
        }
        char line[256];
        std::snprintf(line, sizeof(line), "  %-28s base 0x%llx size 0x%llx\n",
                      module->name.c_str(),
                      static_cast<unsigned long long>(module->GetBaseAddress()),
                      static_cast<unsigned long long>(module->aligned_base_size));
        out << line;
    }

    auto temp = report_file;
    temp += ".tmp";
    {
        std::ofstream file(temp, std::ios::trunc);
        file << out.str();
    }
    MoveFileExW(temp.c_str(), report_file.c_str(), MOVEFILE_REPLACE_EXISTING);
}

} // namespace

WaitScope::WaitScope(const char* kind, const void* object, std::string_view name) noexcept
    : owner{false} {
    if (!g_started.load(std::memory_order_relaxed) || t_depth++ > 0) {
        return;
    }
    owner = true;
    auto* slot = CurrentSlot();
    std::scoped_lock lk{slot->lock};
    slot->kind = kind;
    slot->object = object;
    slot->name.assign(name);
    auto* thread = Libraries::Kernel::g_curthread;
    if (thread != nullptr) {
        slot->thread_name = thread->name;
        slot->guest_tid = thread->tid.load(std::memory_order_relaxed);
    } else {
        slot->thread_name = "<host>";
        slot->guest_tid = 0;
    }
    volatile uintptr_t marker = 0;
    slot->stack_pointer = reinterpret_cast<uintptr_t>(&marker);
    slot->since = Clock::now();
    slot->active = true;
}

WaitScope::~WaitScope() {
    if (!g_started.load(std::memory_order_relaxed)) {
        return;
    }
    if (t_depth > 0) {
        --t_depth;
    }
    if (owner && t_slot != nullptr) {
        std::scoped_lock lk{t_slot->lock};
        t_slot->active = false;
    }
}

void Start(const std::filesystem::path& report_file) {
    if (g_started.exchange(true)) {
        return;
    }
    std::thread([report_file] {
        for (;;) {
            std::this_thread::sleep_for(ReportInterval);
            try {
                WriteReport(report_file);
            } catch (...) {
            }
        }
    }).detach();
}

} // namespace SingStarHost::HangProbe
