// SPDX-License-Identifier: GPL-2.0-or-later
// Included inside Vulkan in the diagnostic presenter only.
namespace Shelf {
constexpr unsigned lines = 6;

struct Strips {
    std::atomic_bool busy{false};
    unsigned id, width, height;
    bool packed10;
    VideoCore::Buffer buffer;

    Strips(const Instance& instance, unsigned number, vk::Extent2D extent, bool hdr)
        : id(number), width(extent.width), height(extent.height), packed10(hdr),
          buffer(instance, 0, (width + height) * lines * 4, VideoCore::MemoryType::HostCached) {}

    void Copy(vk::CommandBuffer cmd, vk::Image image) {
        std::array<vk::BufferImageCopy, lines * 2> regions{};
        for (unsigned i = 0; i < regions.size(); ++i) {
            const bool horizontal = i < lines;
            const unsigned pos = 25 + 10 * (i % lines);
            const unsigned offset = horizontal ? i * width : lines * width + (i - lines) * height;
            regions[i] = vk::BufferImageCopy{
                .bufferOffset = offset * 4,
                .imageSubresource = {vk::ImageAspectFlagBits::eColor, 0, 0, 1},
                .imageOffset = {horizontal ? 0 : int(width * pos / 100),
                                horizontal ? int(height * pos / 100) : 0, 0},
                .imageExtent = {horizontal ? width : 1, horizontal ? 1 : height, 1},
            };
        }
        cmd.copyImageToBuffer(image, vk::ImageLayout::eTransferSrcOptimal, buffer.Handle(), regions);
    }
};

// Keep readback storage alive until the scheduler has consumed it. Never stall the
// presentation thread if the GPU is more than six submissions behind.
std::array<std::shared_ptr<Strips>, 6> pool;
std::shared_ptr<Strips> Acquire(const Instance& instance, unsigned id, vk::Extent2D extent, bool hdr) {
    for (auto& slot : pool) {
        if (slot && slot->busy.exchange(true)) continue;
        if (!slot || slot->width != extent.width || slot->height != extent.height ||
            slot->packed10 != hdr) {
            slot = std::make_shared<Strips>(instance, id, extent, hdr);
            slot->busy = true;
        }
        slot->id = id;
        return slot;
    }
    return {};
}

// Find translation on each scanline. Require a clear improvement over zero displacement
// and agreement across several independently sampled rows or columns.
struct Motion {
    int pixels = 0;
    unsigned votes = 0;
};

Motion Estimate(const u8* prev, const u8* curr, int length) {
    std::array<int, lines> shifts{};
    const int radius = std::min(320, length / 9);
    for (int& shift : shifts) {
        auto error = [&](int delta) {
            int sum = 0;
            for (int x = length / 6; x < length * 5 / 6; x += std::max(1, length / 160)) {
                sum += std::min(48, std::abs(curr[x] - prev[x - delta]));
            }
            return sum;
        };
        const int baseline = error(0);
        if (baseline > 160) {
            int best = baseline;
            for (int delta = -radius; delta <= radius; ++delta) {
                const int score = error(delta);
                if (score < best) {
                    best = score;
                    shift = delta;
                }
            }
            if (best * 4 > baseline * 3) shift = 0;
        }
        prev += length;
        curr += length;
    }
    Motion result;
    for (int candidate : shifts) {
        if (!candidate) continue;
        unsigned count = 0;
        for (int value : shifts) {
            if (value && std::abs(value - candidate) <= 1) ++count;
        }
        if (count > result.votes) result = {candidate, count};
    }
    return result;
}

// The scheduler runs these callbacks in submission order after the GPU semaphore.
void Analyze(Strips& data) {
    const auto begin = FrameTrace::Clock::now();
    static std::vector<u8> previous, current;
    static unsigned last_id = 0, last_width = 0;
    data.buffer.Invalidate(0, data.buffer.SizeBytes());
    current.resize(data.buffer.SizeBytes() / 4);
    const auto* src = data.buffer.mapped_data.data();
    for (size_t i = 0; i < current.size(); ++i) {
        if (data.packed10) {
            u32 pixel;
            std::memcpy(&pixel, src + 4 * i, 4);
            current[i] = ((pixel >> 2 & 255) + 2 * (pixel >> 12 & 255) + (pixel >> 22 & 255)) / 4;
        } else {
            current[i] = (src[4*i] + 2 * src[4*i+1] + src[4*i+2]) / 4;
        }
    }
    if (previous.size() == current.size() && last_width == data.width && last_id + 1 == data.id) {
        unsigned changed = 0;
        for (size_t i = 0; i < current.size(); ++i) {
            changed += current[i] != previous[i];
        }
        const auto x = Estimate(previous.data(), current.data(), data.width);
        const auto offset = lines * data.width;
        const auto y = Estimate(previous.data() + offset, current.data() + offset, data.height);
        FrameTrace::Record("motion", begin, data.width, data.height, data.id,
                           x.votes >= 3 ? x.pixels : 0, y.votes >= 3 ? y.pixels : 0,
                           std::max(x.votes, y.votes), changed);
    }
    previous.swap(current);
    last_width = data.width;
    last_id = data.id;
}
} // namespace Shelf
