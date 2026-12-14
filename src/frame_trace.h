// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <mutex>

namespace FrameTrace {
using Clock = std::chrono::steady_clock;

// Only linked into the diagnostic host. One monotonic time base for all producer threads.
inline void Record(const char* event, Clock::time_point start = Clock::now(),
                   unsigned width = 0, unsigned height = 0, unsigned id = 0,
                   int dx = 0, int dy = 0, unsigned votes = 0, unsigned changed = 0) {
    using namespace std::chrono;
    static std::mutex mutex;
    static const auto origin = Clock::now();
    static const auto epoch = duration_cast<microseconds>(system_clock::now().time_since_epoch());
    static auto flush_time = origin;
    static FILE* file = []() -> FILE* {
        const auto path = _wgetenv(L"SINGSTAR_FRAME_TRACE");
        FILE* output = path ? _wfopen(path, L"wb") : nullptr;
        if (output) {
            static char buffer[65536];
            std::setvbuf(output, buffer, _IOFBF, sizeof(buffer));
            std::fputs("unix_us,event,duration_us,width,height,id,dx,dy,votes,changed\n", output);
        }
        return output;
    }();
    if (!file) return;
    const auto now = Clock::now();
    const auto stamp = epoch + duration_cast<microseconds>(now - origin);
    std::scoped_lock lock{mutex};
    std::fprintf(file, "%lld,%s,%lld,%u,%u,%u,%d,%d,%u,%u\n", static_cast<long long>(stamp.count()), event,
                 static_cast<long long>(duration_cast<microseconds>(now - start).count()),
                 width, height, id, dx, dy, votes, changed);
    if (now - flush_time >= milliseconds(500)) {
        std::fflush(file);
        flush_time = now;
    }
}
void SampleDisplayClock(unsigned id);
} // namespace FrameTrace
