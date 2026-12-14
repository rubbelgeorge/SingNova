// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdlib>

namespace PreviewWait {
using Clock = std::chrono::steady_clock;
inline std::atomic<Clock::time_point> last_audio_read{};
inline std::condition_variable_any wake;

inline bool Enabled() {
    static const bool enabled = !std::getenv("SINGSTAR_ORIGINAL_PREVIEW_WAIT");
    return enabled;
}

// Limit the change to the audio-preview handover. The player also uses this
// worker for full songs, where the normal timing must be preserved.
inline bool InHandover() {
    return Enabled() && Clock::now() - last_audio_read.load() < std::chrono::milliseconds(500);
}
} // namespace PreviewWait
