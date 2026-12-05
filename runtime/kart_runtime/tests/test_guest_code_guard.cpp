// SPDX-License-Identifier: GPL-3.0-or-later
#include "../guest_code_guard.h"
#include <cassert>
#include <iostream>
using namespace KartRuntime;
int main() {
    const GuestModuleLayout m{"main",0x1000,0x5000,0x1000,0x2000,0x1004};
    unsigned n=0, calls=0;
    auto check=[&](bool ok){assert(ok);++n;};
    check(ValidGuardSpan(m,0x1000,0x3000));
    check(ValidGuardSpan(m,0x1004,0x1008));
    check(!ValidGuardSpan(m,0xffc,0x1004));
    check(!ValidGuardSpan(m,0x1000,0x3004));
    check(!ValidGuardSpan(m,0x1001,0x1008));
    check(!ValidGuardSpan(m,0x1000,0x1007));
    check(!ValidGuardSpan(m,0x2000,0x2000));
    check(!ValidGuardSpan(m,0x2000,0x1000));
    check(!ValidGuardSpan(m,0x1000,UINT64_MAX));
    auto bad=m; bad.text_size=UINT64_MAX; check(!ValidGuardSpan(bad,0x1000,0x1004));
    bad=m; bad.text_offset=bad.size; check(!ValidGuardSpan(bad,0x1000,0x1004));
    auto mapped=[&](uint64_t a,uint64_t s){++calls;return a==0x2000 && s==0x2000;};
    check(ValidGuardMapping(m,0x1000,0x1000,0x3000,0x4000,mapped));
    check(calls==1);
    check(!ValidGuardMapping(m,0,0x1000,0x3000,0x4000,mapped));
    check(!ValidGuardMapping(m,0x2000,0x1000,0x3000,0x6000,mapped));
    check(!ValidGuardMapping(m,0x1000,0x1000,0x3000,0x3fff,mapped));
    check(!ValidGuardMapping(m,0x1000,0x1000,0x3000,0x1000,mapped));
    check(calls==1);
    check(!ValidGuardMapping(m,0x1000,0x1004,0x3000,0x4000,mapped));
    check(calls==2);
    bad=m;bad.base=UINT64_MAX-0xfff;
    check(!ValidGuardMapping(bad,bad.base,0x1000,0x3000,UINT64_MAX,mapped));
    check(calls==2);
    std::cout << "PASS " << n << " GW1 span and mapping cases\n";
}
