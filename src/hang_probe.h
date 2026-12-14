// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <filesystem>
#include <string_view>

// Diagnostic for the boot hang: records which kernel primitive every guest thread is blocked
// on, and a watchdog writes long waits plus guest return addresses to a text file.
namespace SingStarHost::HangProbe {

class WaitScope {
public:
    WaitScope(const char* kind, const void* object, std::string_view name = {}) noexcept;
    ~WaitScope();
    WaitScope(const WaitScope&) = delete;
    WaitScope& operator=(const WaitScope&) = delete;

private:
    bool owner;
};

void Start(const std::filesystem::path& report_file);

} // namespace SingStarHost::HangProbe
