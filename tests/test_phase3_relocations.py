from pathlib import Path
import sys
if len(sys.argv) != 3:
    raise SystemExit('usage: test_phase3_relocations.py <patched-arm_recomp.cpp> <generated-cpp>')
src=Path(sys.argv[1]).read_text()
a=src.index('    struct DynInfo {'); b=src.index('    // Put DT_RELASZ/DT_PLTRELSZ back',a)
methods=src[a:b]
pre=r'''#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <iostream>
#include <map>
#include <mutex>
#include <string>
#include <unordered_map>
#include <vector>
#include <sys/wait.h>
#include <unistd.h>
#include <signal.h>
#include "guest_module_layout.h"
#include "strict_relocation.h"
using u8=uint8_t; using u16=uint16_t; using u32=uint32_t; using u64=uint64_t;
#define LOG_CRITICAL(...) ((void)0)
#define LOG_ERROR(...) ((void)0)
#define LOG_INFO(...) ((void)0)
constexpr u64 kUnresolvedImportTrap=0xffffffff00000000ULL;
const std::string kTrackSlotPrefix;
bool HasRecompLayoutValidator(){return true;}
std::map<u64,KartRuntime::GuestModuleLayout> g_validated_layouts;
bool g_strict_relocations_committed=false;
const std::string kRelaPolicy="rtld-only";
std::mutex g_rela_restore_lock;
std::vector<std::pair<u64,u64>> g_rela_restore;
struct Memory {
    std::array<u8,0x10000> bytes{};
    bool IsValidVirtualAddressRange(u64 a,u64 n) {return a>=0x1000 && a<=bytes.size() && n<=bytes.size()-a;}
    bool IsValidVirtualAddress(u64 a){return IsValidVirtualAddressRange(a,1);}
    template<class T> T read(u64 a){assert(IsValidVirtualAddressRange(a,sizeof(T)));T t;std::memcpy(&t,bytes.data()+a,sizeof(t));return t;}
    template<class T> void write(u64 a,T t){assert(IsValidVirtualAddressRange(a,sizeof(T)));std::memcpy(bytes.data()+a,&t,sizeof(t));}
    u8 Read8(u64 a){return read<u8>(a);} u16 Read16(u64 a){return read<u16>(a);} u32 Read32(u64 a){return read<u32>(a);} u64 Read64(u64 a){return read<u64>(a);} void Write64(u64 a,u64 v){write(a,v);}
};
struct System {Memory mem; Memory& ApplicationMemory(){return mem;}};
struct Harness {System system; struct Diagnostics {void TrackSlot(u64,u64,const std::string&){}} diagnostics;
'''
post=r'''};
int main(){
    Harness h;auto& m=h.system.mem;
    constexpr u64 r=0x1000,s=0x5000;
    g_validated_layouts={{r,{"rtld",r,0x3000,0,0x1000,0,0x2000,0x1000,0x1200,120,0x1300,32}},
                         {s,{"sdk",s,0x3000,0,0x1000,0,0x2000,0x1000,0x1200,48,0x1300,32}}};
    auto init=[&](u64 base,bool rtld){
        m.write<u32>(base+4,0x1000);m.write<u32>(base+0x1000,0x30444f4d);m.write<u32>(base+0x1004,0x1000);
        u64 p=base+0x2000;auto dyn=[&](u64 t,u64 v){m.Write64(p,t);m.Write64(p+8,v);p+=16;};
        dyn(5,0x1300);dyn(6,0x1200);dyn(10,32);dyn(11,24);
        dyn(7,0x1400);dyn(8,rtld ? 6*24 : 24);dyn(9,24);
        if(rtld){dyn(23,0x1500);dyn(2,24);dyn(20,7);}
        dyn(0,0);
        const char names[]="\0external\0weak\0local\0absolute\0";
        std::memcpy(m.bytes.data()+base+0x1300,names,sizeof(names));
        auto sym=[&](u32 i,u32 name,u8 info,u16 sh,u64 val){u64 a=base+0x1200+i*24;m.write(a,name);m.write(a+4,info);m.write(a+6,sh);m.Write64(a+8,val);};
        if(rtld){sym(1,1,0x12,0,0);sym(2,10,0x20,0,0);sym(3,15,0x01,1,0x800);sym(4,21,0x11,0xfff1,0x1234);}
        else{sym(1,1,0x12,1,0x400);}
    };
    init(r,true);init(s,false);
    auto rela=[&](u32 i,u64 dst,u32 type,u32 sym,u64 add){u64 p=r+0x1400+24*i;m.Write64(p,dst);m.Write64(p+8,(u64(sym)<<32)|type);m.Write64(p+16,add);};
    rela(0,0x2200,0x403,0,0x300);rela(1,0x2208,0x402,1,0);rela(2,0x2210,0x401,2,0);rela(3,0x2218,0x101,3,~u64(3));rela(4,0x2220,0x101,4,8);rela(5,0x2228,0,0,0);
    // A separate PLT relocation for rtld, and a relocation that remains the SDK's responsibility.
    m.Write64(r+0x1500,0x2230);m.Write64(r+0x1508,(u64(1)<<32)|0x402);m.Write64(r+0x1510,0);
    m.Write64(s+0x1400,0x2200);m.Write64(s+0x1408,0x403);m.Write64(s+0x1410,0x100);
    const auto initial=m.bytes;
    Harness::DynInfo rd,sd;assert(h.ParseDynamic(r,rd));assert(h.ParseDynamic(s,sd));
    std::unordered_map<std::string,u64> exports;h.IndexExports(rd,exports);h.IndexExports(sd,exports);assert(exports.at("external")==s+0x400);
    KartRuntime::RelocationTransaction tx;u32 applied=0,unresolved=0;
    h.ApplyRelocTable(rd,rd.rela_va,rd.rela_sz,rd.rela_ent,exports,applied,unresolved,&tx);
    assert(m.Read64(r+0x2200)==0);assert(applied==4);assert(unresolved==1);
    assert(tx.Commit([&](u64 a,u64& v){v=m.Read64(a);return true;},[&](u64 a,u64 v){m.Write64(a,v);return true;})==KartRuntime::RelocationCommit::Committed);
    assert(m.Read64(r+0x2200)==r+0x300);assert(m.Read64(r+0x2208)==s+0x400);assert(m.Read64(r+0x2210)==0);assert(m.Read64(r+0x2218)==r+0x800-4);assert(m.Read64(r+0x2220)==0x123c);assert(m.Read64(r+0x2228)==0);
    std::cout<<"PASS exact engine methods: MOD0, dynamic metadata, exports, RELATIVE, JUMP_SLOT, weak GLOB_DAT, local ABS64, absolute ABS64, NONE; writes staged before commit\n";
    // Exercise the exact full engine operation, including finalization and idempotence.
    Harness full;full.system.mem.bytes=initial;
    auto& fm=full.system.mem;
    const std::map<u64,std::string> modules{{r,"rtld"},{s,"sdk"}};
    full.ApplyAllRelocations(modules);
    assert(g_strict_relocations_committed);
    assert(fm.Read64(r+0x2200)==r+0x300);
    assert(fm.Read64(r+0x2208)==s+0x400);
    assert(fm.Read64(r+0x2230)==s+0x400);
    assert(fm.Read64(rd.rela_sz_va)==0 && fm.Read64(rd.jmprel_sz_va)==0);
    assert(fm.Read64(sd.rela_sz_va)==24);
    assert(std::equal(fm.bytes.begin()+s,fm.bytes.begin()+s+0x3000,initial.begin()+s));
    assert(g_rela_restore.empty());
    // The next core must not overwrite guest writes or reparse finalized sizes.
    fm.Write64(r+0x2200,0x12345678);
    const auto after=fm.bytes;
    full.ApplyAllRelocations(modules);
    assert(fm.bytes==after);
    std::cout<<"PASS full engine ApplyAllRelocations: RELA+PLT, zero rtld sizes only, SDK untouched, second invocation no-op\n";
    auto death=[&](auto change){pid_t p=fork();assert(p>=0);if(!p){change();KartRuntime::RelocationTransaction t;u32 a=0,u=0;h.ApplyRelocTable(rd,rd.rela_va,rd.rela_sz,rd.rela_ent,exports,a,u,&t);_Exit(0);}int status;waitpid(p,&status,0);assert(WIFSIGNALED(status)&&WTERMSIG(status)==SIGABRT);};
    death([&]{exports.erase("external");});death([&]{rela(0,0x2200,0x408,0,0);});death([&]{rela(0,0x2200,0x999,0,0);});death([&]{rela(0,0x500,0x403,0,0);});death([&]{rela(1,0x2208,0x402,100,0);});
    m.write<u32>(r+0x1000,0);Harness::DynInfo bad;assert(!h.ParseDynamic(r,bad));
    std::cout<<"PASS rejects unresolved strong, IRELATIVE, unknown relocation, text write, symbol index out of bounds, malformed MOD0\n";
}
'''
Path(sys.argv[2]).write_text(pre+methods+post)
