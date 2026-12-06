// SPDX-License-Identifier: GPL-3.0-or-later
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
static bool fail_registration=false;
static unsigned registrations=0;
static PVOID WINAPI RegisterVeh(ULONG first, PVECTORED_EXCEPTION_HANDLER handler) {
    ++registrations;
    if (fail_registration) return nullptr;
    return ::AddVectoredExceptionHandler(first,handler);
}
// Inject a failure at the OS boundary, not in the implementation under test.
#define AddVectoredExceptionHandler RegisterVeh
#include "direct_memory.h"
#undef AddVectoredExceptionHandler
using namespace KartRuntime::DirectMemory;
namespace {
struct Arena { std::uint8_t* base{}; PageKind kinds[3]{}; };
bool Missing(std::uint64_t){return false;}
bool Mapped(std::uint64_t at){return at>=0x2000 && at<0x3000;}
PageKind Classify(void* raw,std::uint64_t page){
    auto& a=*static_cast<Arena*>(raw);
    assert(page<0x3000 && !(page&0xfff));
    return a.kinds[page/0x1000];
}
bool Commit(void* raw,std::uint64_t page,DWORD protection,bool zero) {
    auto& a=*static_cast<Arena*>(raw);
    auto* p=a.base+page;
    if(!VirtualAlloc(p,0x1000,MEM_COMMIT,PAGE_READWRITE))return false;
    DWORD old{};
    if(!VirtualProtect(p,0x1000,PAGE_READWRITE,&old))return false;
    if(zero)std::memset(p,0,0x1000);
    if(!VirtualProtect(p,0x1000,protection,&old))return false;
    return true;
}
bool Zero(void* raw,std::uint64_t page) {
    if(!Commit(raw,page,PAGE_READONLY,true))return false;
    static_cast<Arena*>(raw)->kinds[page/0x1000]=PageKind::Handler;
    return true;
}
bool Scratch(void* raw,std::uint64_t page) {
    if(!Commit(raw,page,PAGE_READWRITE,true))return false;
    static_cast<Arena*>(raw)->kinds[page/0x1000]=PageKind::Handler;
    return true;
}
bool Sinks(void*,std::uint64_t,std::uint64_t){return false;}
bool Open(void* raw,std::uint64_t page){return Commit(raw,page,PAGE_READWRITE,false);}
void ClearSinks(void*){}
}
int main(){
    Arena arena;
    arena.base=static_cast<std::uint8_t*>(VirtualAlloc(nullptr,0x3000,MEM_RESERVE,PAGE_NOACCESS));
    assert(arena.base);
    const ArenaOps ops{&arena,Classify,Zero,Scratch,Sinks,Open,ClearSinks};
    unsigned n=0;
    const auto check=[&](bool ok){assert(ok);++n;};
    check(!Install(nullptr,0x3000,Mapped,&ops));
    check(!Install(arena.base,0,Mapped,&ops));
    check(!Install(arena.base+1,0x3000,Mapped,&ops));
    check(!Install(arena.base,0x3001,Mapped,&ops));
    check(!Install(arena.base,0x3000,Mapped,nullptr));
    auto invalid=ops;invalid.map_zero=nullptr;
    check(!Install(arena.base,0x3000,Mapped,&invalid));
    check(registrations==0);
    fail_registration=true;
    check(!Install(arena.base,0x3000,Mapped,&ops));
    check(Detail::g_base.load()==nullptr && Detail::g_size.load()==0 && Detail::g_is_mapped.load()==nullptr && !Detail::g_veh);
    fail_registration=false;
    check(Install(arena.base,0x3000,Mapped,&ops));
    check(Detail::g_base.load()==arena.base && Detail::g_size.load()==0x3000 && Detail::g_is_mapped.load()==Mapped);
    const unsigned installed=registrations;
    check(Install(arena.base,0x3000,Mapped,&ops));
    check(!Install(arena.base,0x2000,Mapped,&ops));
    check(!Install(arena.base,0x3000,Missing,&ops));
    invalid=ops;invalid.ctx=nullptr;
    check(!Install(arena.base,0x3000,Mapped,&invalid));
    check(!Install(arena.base+0x1000,0x2000,Mapped,&ops));
    check(registrations==installed);
    // Execute actual CPU accesses, triggering VEH and single-step restoration.
    volatile std::uint64_t* word=reinterpret_cast<volatile std::uint64_t*>(arena.base+0x100);
    check(*word==0);
    *word=0x12345678;
    check(*word==0);
    check(GetStats().unmapped_reads.load()==1 && GetStats().unmapped_writes.load()==1);
    // Mapped guest data: a write opens the page without losing its contents.
    check(Commit(&arena,0x2000,PAGE_READONLY,true));
    arena.kinds[2]=PageKind::Game;
    volatile std::uint64_t* data=reinterpret_cast<volatile std::uint64_t*>(arena.base+0x2100);
    *data=0xabcdef;
    check(*data==0xabcdef && GetStats().opened_pages.load()==1);
    Uninstall();
    check(Detail::g_base.load()==nullptr && !Detail::g_veh);
    check(VirtualFree(arena.base,0,MEM_RELEASE)!=0);
    std::printf("PASS %u Windows DM1 registration/rollback/fault cases\n",n);
}
