#pragma once
#include <algorithm>
#include <chrono>
#include <cstdint>
#include <stdexcept>

namespace os_ext {
// Image priority only seeds a tile's initial value. Waiting changes the tile's
// effective value, never the image's HIGH/normal property.
struct TilePriority {
    static constexpr std::uint8_t normal_initial = 0b00000000;
    static constexpr std::uint8_t high_initial = 0b00000100;
    static constexpr std::uint8_t maximum = 0b11111111;
    static constexpr unsigned default_step_ms = 250;
    std::uint8_t initial;

    static TilePriority from_image(bool high) {
        return {high ? high_initial : normal_initial};
    }
    std::uint8_t effective(std::chrono::milliseconds wait, unsigned step_ms) const {
        if (step_ms == 0) throw std::invalid_argument("zero aging step");
        const auto steps = std::max<std::int64_t>(0, wait.count()) / step_ms;
        // Clamp before addition so even very long waits cannot overflow.
        return static_cast<std::uint8_t>(initial +
            std::min<std::int64_t>(maximum - initial, steps));
    }
};
}
