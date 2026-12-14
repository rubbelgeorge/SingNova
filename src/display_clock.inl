// SPDX-License-Identifier: GPL-2.0-or-later
// DWM reports compositor timing. Its vblank is a reference, not a scanout timestamp.
#include <windows.h>
#include <dwmapi.h>
#pragma comment(lib, "dwmapi.lib")

void FrameTrace::SampleDisplayClock(unsigned id) {
    DWM_TIMING_INFO timing{};
    timing.cbSize = sizeof(timing);
    LARGE_INTEGER now{}, frequency{};
    if (FAILED(DwmGetCompositionTimingInfo(nullptr, &timing)) || !timing.qpcRefreshPeriod ||
        !QueryPerformanceFrequency(&frequency) || !QueryPerformanceCounter(&now)) return;
    const auto sample = Clock::now();
    const auto period = static_cast<long long>(timing.qpcRefreshPeriod);
    const auto delta = now.QuadPart - static_cast<long long>(timing.qpcVBlank);
    const auto phase = (delta % period + period) % period;
    const auto age = std::chrono::microseconds(phase * 1000000 / frequency.QuadPart);
    Record("dwm", sample - age, unsigned(period * 1000000 / frequency.QuadPart), 0, id);
}
