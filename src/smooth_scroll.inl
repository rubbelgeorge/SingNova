// SPDX-License-Identifier: GPL-2.0-or-later
// Shares the guest code writer and the reserved page tail with classic scoring.
// GridWidget + 0x3f8 contains the horizontal animator. Fields 3..5 are
// destination, displayed position and velocity. The widget owns selection.
PS4_SYSV_ABI void AdvanceShelf(float* animator, float dt) {
    struct Track {
        float* owner{};
        ShelfScroll::Motion motion{};
        float position{}, speed{};
    };
    // The UI thread can animate more than one grid during a screen transition.
    static thread_local std::array<Track, 8> tracks{};
    static thread_local unsigned next = 0;
    auto it = std::find_if(tracks.begin(), tracks.end(),
                           [animator](const Track& t) { return t.owner == animator; });
    if (it == tracks.end()) {
        it = tracks.begin() + next++ % tracks.size();
        *it = {};
        it->owner = animator;
    }
    const float target = animator[3];
    float& position = animator[4];
    float& speed = animator[5];
    if (target == position) {
        speed = 0;
        return;
    }
    if (it->motion.target != target || it->position != position || it->speed != speed ||
        speed == 0) {
        it->motion.Begin(position, target, speed);
    }
    it->motion.Advance(dt, position, speed);
    it->position = position;
    it->speed = speed;
#ifdef SINGSTAR_SCROLL_TRACE
    FrameTrace::Record("scroll", FrameTrace::Clock::now(), 0, 0, unsigned(it - tracks.begin()),
                       int(position), int(target));
#endif
}

bool InstallShelfScroll(Core::Module& module) {
    constexpr u64 site = 0x01147e25 - AnalysisImageBase;
    constexpr u64 stub = ThunkAddress + CallSites.size() * ThunkStride - AnalysisImageBase;
    const auto base = module.GetBaseAddress();
    // Match the horizontal animator load, dt load and original call together.
    constexpr u8 original[] = {
        0x49, 0x8d, 0xbf, 0xf8, 0x03, 0x00, 0x00, 0x49, 0x8b, 0x87, 0xe0, 0x03, 0x00, 0x00,
        0xc5, 0xfa, 0x10, 0x80, 0x88, 0x02, 0x00, 0x00, 0xe8, 0xa6, 0x0d, 0xfa, 0xff};
    std::array<u8, 14> jump{};
    if (stub + jump.size() > module.aligned_base_size ||
        std::memcmp(reinterpret_cast<const void*>(base + site + 5 - sizeof(original)),
                    original, sizeof(original)) != 0 ||
        std::memcmp(reinterpret_cast<const void*>(base + stub), jump.data(), jump.size()) != 0) {
        return false;
    }
    jump[0] = 0xff;
    jump[1] = 0x25;
    const auto callback = reinterpret_cast<u64>(&AdvanceShelf);
    std::memcpy(jump.data() + 6, &callback, sizeof(callback));
    constexpr s32 displacement = stub - site - 5;
    return WriteCode(base + stub, jump.data(), jump.size()) &&
           WriteCode(base + site + 1, &displacement, sizeof(displacement));
}
