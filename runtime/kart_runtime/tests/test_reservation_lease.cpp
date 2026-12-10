// SPDX-License-Identifier: GPL-3.0-or-later
#include "../reservation_journal.h"
#include <cassert>
#include <vector>
#include <optional>
int main(){using J=KartRuntime::ReservationJournal;J j;alignas(64) unsigned char ram[8192]{};auto key=reinterpret_cast<uintptr_t>(ram);J::Stamp a,b;
{auto l=j.Acquire();a=l.Capture(key);b=l.Capture(key+128);}
{
 auto lease=j.BeginWrite(ram+16,8);auto l=j.Acquire();assert(!l.Matches(a,key));assert(!l.Matches(l.Capture(key),key));assert(l.Matches(b,key+128));auto moved=std::move(lease);ram[16]=7;
}
{auto l=j.Acquire();assert(l.Matches(l.Capture(key),key));assert(!l.Matches(a,key));}
std::vector<J::Lease> leases;for(int i=0;i<65;i++)leases.push_back(j.BeginWrite(ram+64,1));
{auto l=j.Acquire();assert(!l.Matches(l.Capture(key+128),key+128));}leases.pop_back();
{auto l=j.Acquire();assert(l.Matches(l.Capture(key+128),key+128));assert(!l.Matches(l.Capture(key+64),key+64));}leases.clear();
{auto l=j.Acquire();assert(l.Matches(l.Capture(key+64),key+64));}
}
