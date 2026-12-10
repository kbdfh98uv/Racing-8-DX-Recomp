// SPDX-License-Identifier: GPL-3.0-or-later
#include "../reservation_journal.h"
#include <cassert>
#include <atomic>
#include <barrier>
#include <thread>
#include <iostream>
int main(){using J=KartRuntime::ReservationJournal;J j;alignas(64) unsigned char ram[8192]{};auto key=reinterpret_cast<uintptr_t>(ram);J::Stamp a,b;
{auto l=j.Acquire();a=l.Capture(key);b=l.Capture(key+128);assert(l.Matches(a,key));l.RecordWrite(ram,0);assert(l.Matches(a,key));l.RecordWrite(ram+63,2);assert(!l.Matches(a,key));assert(l.Matches(b,key+128));a=l.Capture(key);}
{auto l=j.Acquire();auto nested=j.Acquire();nested.RecordWrite(ram,1);assert(!l.Matches(a,key));assert(!l.Matches(b,key));b=l.Capture(key+128);l.RecordWrite(ram,8192);assert(!l.Matches(b,key+128));}
std::barrier sync(2);std::atomic<unsigned> failures{0};std::thread writer([&]{for(int i=0;i<10000;++i){sync.arrive_and_wait();{auto g=j.Acquire();ram[0]=0;g.RecordWrite(ram,1);}sync.arrive_and_wait();}});for(int i=0;i<10000;++i){{auto g=j.Acquire();a=g.Capture(key);}sync.arrive_and_wait();sync.arrive_and_wait();{auto g=j.Acquire();if(!g.Matches(a,key))++failures;}}writer.join();assert(failures==10000);std::cout<<"PASS 10000 same-value concurrent invalidations\n";}
