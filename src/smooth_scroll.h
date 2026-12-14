// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once

#include <algorithm>
#include <cmath>

namespace ShelfScroll {
// Units are logical grid pixels and 60 Hz ticks. The grid repeats at about 12 ticks.
// Integrate a linear velocity ramp analytically so variable frame lengths don't
// change the destination. A repeat at tick 12 arrives just before deceleration.
struct Motion {
    static constexpr float ramp = 3.0f;
    static constexpr float brake = 12.0f;
    static constexpr float duration = brake + ramp;
    float origin{}, target{}, initial{}, cruise{}, elapsed{};

    void Begin(float position, float destination, float speed) {
        origin = position;
        target = destination;
        elapsed = 0;
        const float distance = target - origin;
        // Discard momentum on reversal and bound it for a nearby new target.
        initial = distance * speed > 0
                      ? std::copysign(std::min(std::abs(speed), std::abs(distance) / ramp), speed)
                      : 0.0f;
        cruise = (distance - initial * ramp / 2) / brake;
    }

    void Advance(float dt, float& position, float& speed) {
        elapsed += std::clamp(dt * 60.0f, 0.0f, 2.0f);
        if (elapsed >= duration - 0.0001f) {
            position = target;
            speed = 0;
        } else if (elapsed < ramp) {
            speed = initial + (cruise - initial) * elapsed / ramp;
            position = origin + elapsed * (initial + speed) / 2;
        } else if (elapsed <= brake) {
            speed = cruise;
            position = origin + initial * ramp / 2 + cruise * (elapsed - ramp / 2);
        } else {
            const float remaining = duration - elapsed;
            speed = cruise * remaining / ramp;
            position = target - speed * remaining / 2;
        }
    }
};
} // namespace ShelfScroll
