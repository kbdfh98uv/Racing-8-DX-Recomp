// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdlib>
#include <string_view>
#include <vector>

struct Image { int id; };
struct Renderer {
    bool dump_frame = false;
    bool track_drawn_targets = false;
    std::vector<Image*> drawn_targets;
/* EXACT_DEBUG_TARGETS */
};

int main() {
    Renderer r;
    std::array<Image, 40> images{};
    const char* view = std::getenv("KARTRECOMP_NATIVE_VIEW");
    const bool is_grid = view && std::string_view{view} == "grid";
    for (bool dump : {false, true, false, true, false}) {
        r.dump_frame = dump;
        r.BeginDebugTargetTracking();
        assert(r.drawn_targets.empty());
        const auto start_capacity = r.drawn_targets.capacity();
        std::vector<Image*> expected;
        for (size_t i = 0; i < images.size(); ++i) {
            auto* img = &images[(i * 17) % images.size()];
            const std::vector<Image*> colors{nullptr, img, images.data(), img, nullptr};
            r.RecordDebugDrawTargets(colors);
            expected.push_back(img);
        }
        r.RecordDebugDrawTargets({});
        if (dump || is_grid) {
            // Simultaneous color targets enter in encounter order; null and
            // repeated bindings don't add entries.
            assert(r.drawn_targets == expected);
        } else {
            assert(r.drawn_targets.empty());
            assert(r.drawn_targets.capacity() == start_capacity);
        }
    }
}
