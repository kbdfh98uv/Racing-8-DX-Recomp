// SPDX-License-Identifier: GPL-3.0-or-later
#include "../strict_relocation.h"
#include <cassert>
#include <map>
#include <iostream>
using namespace KartRuntime;
int main() {
    unsigned n=0;
    auto check=[&](bool b){assert(b);++n;};
    check(RangeContains(0x1000,0x100,0x10f8,8));
    check(!RangeContains(0x1000,0x100,0x10fc,8));
    check(!RangeContains(0x1000,0x100,0xff8,8));
    check(!RangeContains(UINT64_MAX-7,8,UINT64_MAX-7,8));
    RelocationTransaction tx;
    check(!tx.Stage(0x1000,0x100,0x1001,42));
    check(tx.Stage(0x1000,0x100,0x1000,42));
    check(tx.Stage(0x1000,0x100,0x1008,43));
    std::map<uint64_t,uint64_t> memory{{0x1000,1},{0x1008,2}};
    auto read=[&](uint64_t a,uint64_t& v){if (!memory.contains(a)) return false;v=memory[a];return true;};
    auto write=[&](uint64_t a,uint64_t v){memory[a]=v;return true;};
    check(tx.Commit(read,write)==RelocationCommit::Committed);
    check(memory[0x1000]==42 && memory[0x1008]==43);
    memory[0x1000]=1; memory[0x1008]=2;
    auto fail=[&](uint64_t a,uint64_t v){memory[a]=v;return v!=43;};
    check(tx.Commit(read,fail)==RelocationCommit::RolledBack);
    check(memory[0x1000]==1 && memory[0x1008]==2);
    auto fail_restore=[&](uint64_t a,uint64_t v){memory[a]=v;return v!=43 && v!=2;};
    check(tx.Commit(read,fail_restore)==RelocationCommit::RollbackFailed);
    memory.erase(0x1008);
    check(tx.Commit(read,write)==RelocationCommit::Rejected);
    check(memory[0x1000]==1 && !memory.contains(0x1008));
    memory[0x1008]=2;
    check(tx.Stage(0x1000,0x100,0x1008,44));
    check(tx.Commit(read,write)==RelocationCommit::Rejected);
    check(memory[0x1000]==1 && memory[0x1008]==2);
    std::cout << "PASS " << n << " strict relocation transaction cases\n";
}
