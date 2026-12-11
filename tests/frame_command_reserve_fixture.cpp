// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <stdexcept>
#include <vector>

struct Command { unsigned number; };
using u64 = std::uint64_t;
/* EXACT_FRAME_COMMAND */
/* EXACT_RESERVE */
int main() {
    std::vector<Command> backing(32768);
    for (unsigned i=0; i<backing.size(); ++i) backing[i].number=i;
    for (const auto& batches : std::vector<std::vector<size_t>>{
             {}, {0,0}, {1,1,1}, {1,0,4096,1,512}, {32768},
             std::vector<size_t>(8192,1), std::vector<size_t>(384,64)}) {
        std::vector<FrameCommand> frame;
        size_t id=0, allocations=0, old_allocations=0;
        for (size_t n : batches) {
            const size_t before=frame.capacity();
            if (id+n>id) ++old_allocations;
            ReserveFrameCommands(frame,n);
            if (before!=frame.capacity()) {
                ++allocations;
                assert(frame.capacity()>=id+n && frame.capacity()-(id+n)<=512);
                if (!before) assert(frame.capacity()==n);
            }
            for (size_t j=0; j<n; ++j,++id)
                frame.push_back({&backing[id], id+1, id*4});
        }
        for (size_t j=0; j<frame.size(); ++j) {
            assert(frame[j].cmd==&backing[j] && frame[j].cmd->number==j);
            assert(frame[j].snap==j+1 && frame[j].snap_size==j*4);
        }
        if (batches.size()>100) assert(allocations*5<old_allocations);
        try {
            ReserveFrameCommands(frame,SIZE_MAX);
            assert(false);
        } catch (const std::length_error&) {
            assert(frame.size()==id);
        }
    }
}
