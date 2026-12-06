# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the exact strict frontend callbacks, with synthetic loader and hook boundaries."""
from pathlib import Path
import sys
if len(sys.argv)!=3:
    raise SystemExit("usage: test_aot_frontend.py <patched frontend.cpp> <output.cpp>")
src=Path(sys.argv[1]).read_text()
def extract(start,end,from_index=0):
    a=src.index(start,from_index)
    return src[a:src.index(end,a)]
state=extract("    static std::vector<RecompModule> s_recomp_modules;", "    if (!s_recomp_modules.empty()) return false;")
lookup=extract("        Core::SetRecompLookup([](u64 pc)", "        // SetRecompLookup may reset")
layout=extract("        Core::SetRecompLayoutValidator([]", "#endif\n        // Route base")
setter=extract("        Core::SetRecompBaseSetter([]", "    }\n    return true;\n}",src.index("        Core::SetRecompLayoutValidator([]"))
# Use the original module record as well; only the engine-facing interfaces are stubs.
record=extract("struct RecompModule {", "\n#ifdef _WIN32")
pre=r'''#define KARTRECOMP_ENGINE 1
#include "kart_native_library.h"
#include "aot_dispatch.h"
#include "guest_module_layout.h"
#include "guest_context_abi.h"
#include "guest_code_guard.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <string>
#include <vector>
#include <thread>
#include <sys/wait.h>
#include <unistd.h>
using u64=uint64_t;
#define LOG_CRITICAL(...) ((void)0)
#define LOG_INFO(...) ((void)0)
namespace Core {
using RecompBlockFn=void(*)(void*);
using RecompDirectMemSetter=unsigned(*)(uint8_t*,u64);
using RecompVerifyCodeFn=unsigned(*)(const uint8_t*);
using Layout=bool(*)(std::span<const KartRuntime::GuestModuleLayout>,u64,u64,u64);
static RecompBlockFn (*lookup)(u64);
static Layout validate;
static void (*assign)(size_t,const char*,u64);
void SetRecompLookup(decltype(lookup) f){lookup=f;}
void SetRecompLayoutValidator(Layout f){validate=f;}
void SetRecompBaseSetter(decltype(assign) f){assign=f;}
namespace KartHookTrace {bool CoverageEnabled(){return false;} bool StringWatchEnabled(){return false;}}
namespace RecompHooks {static bool active=false; bool MayHook(u64 pc){return active && pc==0x3000;}}
namespace RecompGaps {void NoteImage(u64,const std::string&){}}
}
static unsigned observed=0;
static bool handled=false;
int recomp_call_hooks(void* raw){
    ++observed;
    auto& ctx=*static_cast<KartRuntime::GuestContextView*>(raw);
    ctx.x[2]++;
    if(handled){ctx.x[0]+=100;ctx.pc=ctx.x[30];return 1;}
    return 0;
}
'''
post=r'''
}
using Layout=KartRuntime::GuestModuleLayout;
using Context=KartRuntime::GuestContextView;
RecompModule Load(const char* file,const char* name){
    RecompModule m{};
    m.library=KartStaticRecomp::NativeLibrary(file);
    assert(m.library);
    m.name=name;
    m.lookup=m.library.Symbol<decltype(m.lookup)>("recomp_image_lookup");
    m.set_base=m.library.Symbol<decltype(m.set_base)>("recomp_image_set_base");
    m.run_slice=m.library.Symbol<decltype(m.run_slice)>("recomp_image_run_slice");
    m.index=m.library.Symbol<decltype(m.index)>("recomp_image_index");
    m.extern_v1=m.library.Symbol<decltype(m.extern_v1)>("recomp_image_extern_v1");
    m.entry=m.library.Symbol<decltype(m.entry)>("recomp_image_entry");
    m.guard_lo=0;m.guard_end=8;
    assert(m.lookup&&m.set_base&&m.run_slice&&m.index&&m.extern_v1&&m.entry);
    return m;
}
int main(int argc,char** argv){
    assert(argc==3);
    std::vector<RecompModule> modules;
    modules.push_back(Load(argv[1],"main"));
    modules.push_back(Load(argv[2],"sdk"));
    RegisterSynthetic(std::move(modules));
    assert(!Core::lookup(0x1000));
    const std::array<Layout,2> valid{{{"main",0x1000,0x1000,0,0x100,0},{"sdk",0x3000,0x1000,0,0x100,0}}};
    auto bad=valid;bad[1].name="subsdk0";assert(!Core::validate(bad,0x1000,0x4000,0x1000));
    bad=valid;bad[1].base=0x1000;assert(!Core::validate(bad,0x1000,0x4000,0x1000));
    bad=valid;bad[1].text_size=4;assert(!Core::validate(bad,0x1000,0x4000,0x1000));
    assert(!Core::validate(std::span{valid}.first(1),0x1000,0x4000,0x1000));
    assert(Core::validate(valid,0x1000,0x4000,0x1000));
    auto death=[](size_t index,const char* name,u64 base){
        pid_t p=fork();assert(p>=0);
        if(!p){Core::assign(index,name,base);_Exit(0);}
        int status=0;assert(waitpid(p,&status,0)==p&&WIFSIGNALED(status)&&WTERMSIG(status)==SIGABRT);
    };
    death(0,"sdk",0x1000);death(0,"main",0x2000);death(2,"sdk",0x3000);
    Core::assign(0,"main",0x1000);assert(!Core::lookup(0x1000));
    Core::assign(1,"sdk",0x3000);
    assert(Core::lookup(0x1000)&&Core::lookup(0x3000));
    for(auto pc:{0ULL,0x1001ULL,0x1004ULL,0x2000ULL,0x3004ULL,0x4000ULL})assert(!Core::lookup(pc));
    auto run=[](){Context c{};c.x[1]=0x3000;c.x[30]=0x5000;Core::lookup(0x1000)(&c);return c;};
    auto c=run();assert(c.x[0]==11&&c.pc==0x5000&&observed==0);
    Core::RecompHooks::active=true;
    c=run();assert(c.x[0]==11&&c.x[2]==1&&c.pc==0x5000&&observed==1);
    handled=true;c=run();assert(c.x[0]==101&&c.x[2]==1&&c.pc==0x5000&&observed==2);
    Core::RecompHooks::active=false;
    std::array<std::thread,4> workers;
    for(auto& t:workers)t=std::thread([&]{for(int i=0;i<10000;++i){const auto v=run();assert(v.x[0]==11&&v.pc==0x5000);}});
    for(auto& t:workers)t.join();
    std::puts("PASS exact frontend lookup/layout/base/XM1 callbacks; 3 fatal base mismatches, hook observer/handled, 40000 concurrent calls");
}
'''
Path(sys.argv[2]).write_text(pre+record+"\nvoid RegisterSynthetic(std::vector<RecompModule> modules){\n"+state+"\n    s_recomp_modules=std::move(modules);\n"+lookup+layout+setter+post)
