// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include "common/types.h"

// Diagnostic for animation smoothness: counts how often the game reaches a clock, an audio port
// or the video decoder, and logs once per second how regular those calls are, per call site.
namespace SingStarHost::CadenceProbe {

// A call the game made into the runtime. The guest call chain is recovered from the stack above
// return_slot, so calls through the same helper are told apart by who called the helper.
void NoteGuestCall(const char* source, const void* return_slot);

// A call identified by a value of its own, such as an audio port handle.
void NoteKeyed(const char* source, u64 key);

} // namespace SingStarHost::CadenceProbe
