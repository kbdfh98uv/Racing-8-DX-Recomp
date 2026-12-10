// SPDX-License-Identifier: GPL-3.0-or-later
#include "../reservation_journal.h"
#include <cassert>
#include <atomic>
#include <barrier>
#include <cstring>
#include <thread>
#include <iostream>
int main(){
    using J=KartRuntime::ReservationJournal;
    J journal;
    alignas(64) uint64_t reports[32]{};
    auto* raw=reinterpret_cast<unsigned char*>(reports);
    const auto key=reinterpret_cast<uintptr_t>(raw);
    J::Stamp first,second,unrelated;
    {
        auto g=journal.Acquire();
        first=g.Capture(key);second=g.Capture(key+64);unrelated=g.Capture(key+128);
        // Same-value asynchronous report must invalidate a prior reservation.
        g.StoreScalar(raw,uint64_t{0});
        assert(!g.Matches(first,key)&&g.Matches(second,key+64));
        first=g.Capture(key);
        // A deliberately unaligned report crosses a reservation granule.
        g.StoreScalar(raw+63,UINT32_C(0x12345678));
        uint32_t observed{};std::memcpy(&observed,raw+63,sizeof(observed));
        assert(observed==UINT32_C(0x12345678));
        assert(!g.Matches(first,key)&&!g.Matches(second,key+64));
        assert(g.Matches(unrelated,key+128));
    }
    std::barrier sync(2);
    std::thread writer([&]{for(unsigned i=0;i<10000;++i){
        sync.arrive_and_wait();
        {auto g=journal.Acquire();g.StoreScalar(raw,uint64_t{0});}
        sync.arrive_and_wait();
    }});
    for(unsigned i=0;i<10000;++i){
        {auto g=journal.Acquire();first=g.Capture(key);}
        sync.arrive_and_wait();sync.arrive_and_wait();
        {auto g=journal.Acquire();assert(!g.Matches(first,key));}
    }
    writer.join();
    std::cout<<"PASS GPU report scalar stores: cross-granule and 10000 same-value invalidations\n";
}
