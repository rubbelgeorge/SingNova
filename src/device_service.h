// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

namespace Core::Loader {
class SymbolsResolver;
}

// libSceDeviceService (module libSceMbus): reports the Windows recording device to the game as
// the USB microphone SingStar looks for, so it opens it through sceAudioInDeviceHqOpen.
namespace SingStarHost::DeviceService {

void RegisterLib(Core::Loader::SymbolsResolver* sym);

} // namespace SingStarHost::DeviceService
