// SPDX-License-Identifier: GPL-3.0-or-later
#include "../reservation_journal.h"
#include <atomic>
#include <cassert>
#include <barrier>
#include <cstdint>
#include <iostream>
#include <thread>

using J=KartRuntime::ReservationJournal;
template<class T> void exercise() {
    J j;alignas(64) T word=static_cast<T>(0x55aa55aa55aa55aaULL);
    const T a=word,b=static_cast<T>(~word);
    const auto key=reinterpret_cast<uintptr_t>(&word);
    std::barrier start(2);std::atomic<bool> done=false;
    std::thread writer([&]{start.arrive_and_wait();for(unsigned i=0;i<100000;++i){
        auto g=j.Acquire();g.StoreScalar(&word,i&1?a:b);
    }done.store(true,std::memory_order_release);});
    start.arrive_and_wait();unsigned reads=0;
    do {const auto value=J::LoadScalar<T>(&word);assert(value==a||value==b);++reads;}
    while(!done.load(std::memory_order_acquire));writer.join();assert(reads);
    {auto g=j.Acquire();const auto stamp=g.Capture(key);g.StoreScalar(&word,J::LoadScalar<T>(&word));assert(!g.Matches(stamp,key));}
    alignas(64) unsigned char raw[128]{};
    {auto g=j.Acquire();g.StoreScalar(raw+63,a);assert(J::LoadScalar<T>(raw+63)==a);}
    std::cout<<sizeof(T)<<":"<<reads<<" ";
}
int main(){exercise<uint8_t>();exercise<uint16_t>();exercise<uint32_t>();exercise<uint64_t>();std::cout<<"PASS\n";}
