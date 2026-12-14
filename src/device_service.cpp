// SPDX-License-Identifier: GPL-2.0-or-later

#include "device_service.h"

#include <cstring>

#include "common/logging/log.h"
#include "common/types.h"
#include "core/libraries/error_codes.h"
#include "core/libraries/libs.h"

namespace SingStarHost::DeviceService {
namespace {

// Layout read from the eboot's device scan (offset 0x1f85e0): 0x70-byte records with the device
// id first, USB vendor and product ids at 0x58/0x5a and the recording channel count at 0x5f.
constexpr u32 DeviceClassUsbAudio = 0x1001;
constexpr u32 DeviceInfoSize = 0x70;
constexpr size_t DeviceIdOffset = 0x00;
constexpr size_t VendorIdOffset = 0x58;
constexpr size_t ProductIdOffset = 0x5a;
constexpr size_t RecordChannelsOffset = 0x5f;

// First entry of the game's supported-microphone table: the wired SingStar USB microphone pair,
// stereo at 48 kHz with one singer per channel.
constexpr u64 MicrophoneDeviceId = 1;
constexpr u16 MicrophoneVendorId = 0x1415;
constexpr u16 MicrophoneProductId = 0x0000;
constexpr u8 MicrophoneChannels = 2;

s32 PS4_SYSV_ABI sceDeviceServiceInitialize(void*, void*) {
    LOG_INFO(Lib_AudioIn, "called");
    return ORBIS_OK;
}

s32 PS4_SYSV_ABI sceDeviceServiceTerminate() {
    LOG_INFO(Lib_AudioIn, "called");
    return ORBIS_OK;
}

u64 PS4_SYSV_ABI sceDeviceServiceGetEventState(u32) {
    return 0;
}

s32 PS4_SYSV_ABI sceDeviceServiceQueryDeviceInfo_(u32 device_class, u32, u32, void* infos,
                                                   u32 max_count, s32* count, void*,
                                                   u32 info_size) {
    if (count == nullptr) {
        return ORBIS_OK;
    }
    *count = 0;
    if (device_class != DeviceClassUsbAudio || infos == nullptr || max_count == 0 ||
        info_size < DeviceInfoSize) {
        LOG_INFO(Lib_AudioIn, "class={:#x} max={} size={:#x}: no devices", device_class, max_count,
                 info_size);
        return ORBIS_OK;
    }

    auto* info = static_cast<u8*>(infos);
    std::memset(info, 0, info_size);
    std::memcpy(info + DeviceIdOffset, &MicrophoneDeviceId, sizeof(MicrophoneDeviceId));
    std::memcpy(info + VendorIdOffset, &MicrophoneVendorId, sizeof(MicrophoneVendorId));
    std::memcpy(info + ProductIdOffset, &MicrophoneProductId, sizeof(MicrophoneProductId));
    info[RecordChannelsOffset] = MicrophoneChannels;
    *count = 1;
    LOG_INFO(Lib_AudioIn, "reporting USB microphone {:04x}:{:04x} as device {}",
             MicrophoneVendorId, MicrophoneProductId, MicrophoneDeviceId);
    return ORBIS_OK;
}

} // namespace

void RegisterLib(Core::Loader::SymbolsResolver* sym) {
    LIB_FUNCTION("84fDxStrG44", "libSceDeviceService", 1, "libSceMbus",
                 sceDeviceServiceInitialize);
    LIB_FUNCTION("Uq8uW74rVpU", "libSceDeviceService", 1, "libSceMbus", sceDeviceServiceTerminate);
    LIB_FUNCTION("9ddRUOV8Q5A", "libSceDeviceService", 1, "libSceMbus",
                 sceDeviceServiceGetEventState);
    LIB_FUNCTION("UNMEa+5lrUA", "libSceDeviceService", 1, "libSceMbus",
                 sceDeviceServiceQueryDeviceInfo_);
}

} // namespace SingStarHost::DeviceService
