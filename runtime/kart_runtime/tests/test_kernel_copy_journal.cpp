// SPDX-License-Identifier: GPL-3.0-or-later
#include "../reservation_journal.h"
#include <array>
#include <barrier>
#include <cassert>
#include <cstring>
#include <iostream>
#include <thread>

int main() {
    using J=KartRuntime::ReservationJournal;
    J journal;
    alignas(64) std::array<unsigned char,256> ram{};
    std::array<unsigned char,32> same{};
    const auto key=reinterpret_cast<uintptr_t>(ram.data());
    std::barrier sync(2);
    std::thread writer([&] {
        for (unsigned i=0;i<10000;++i) {
            sync.arrive_and_wait();
            {
                // A copy destination can straddle two physical granules.
                auto lease=journal.BeginWrite(ram.data()+48,same.size());
                sync.arrive_and_wait();
                std::memcpy(ram.data()+48,same.data(),same.size());
                sync.arrive_and_wait();
            }
            sync.arrive_and_wait();
        }
    });
    for(unsigned i=0;i<10000;++i) {
        J::Stamp first,second,independent;
        {
            auto g=journal.Acquire();
            first=g.Capture(key);second=g.Capture(key+64);independent=g.Capture(key+128);
            assert(g.Matches(first,key)&&g.Matches(second,key+64));
        }
        sync.arrive_and_wait();sync.arrive_and_wait();
        {
            auto g=journal.Acquire();
            assert(!g.Matches(first,key)&&!g.Matches(second,key+64));
            assert(!g.Matches(g.Capture(key),key)&&!g.Matches(g.Capture(key+64),key+64));
            assert(g.Matches(independent,key+128));
        }
        sync.arrive_and_wait();sync.arrive_and_wait();
        {
            auto g=journal.Acquire();
            assert(!g.Matches(first,key)&&!g.Matches(second,key+64));
            assert(g.Matches(g.Capture(key),key)&&g.Matches(g.Capture(key+64),key+64));
            assert(g.Matches(independent,key+128));
        }
    }
    writer.join();
    // A partial failure/early return still releases the lease and invalidates.
    J::Stamp before;
    {auto g=journal.Acquire();before=g.Capture(key);}
    auto partial=[&] {auto lease=journal.BeginWrite(ram.data(),8);ram[0]=42;return false;};
    assert(!partial());
    {auto g=journal.Acquire();assert(!g.Matches(before,key)&&g.Matches(g.Capture(key),key));}
    assert(ram[0]==42);
    std::cout<<"PASS kernel copy lease: 10000 concurrent cross-granule copies and early exit\n";
}
