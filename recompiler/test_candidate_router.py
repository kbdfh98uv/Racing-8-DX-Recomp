# SPDX-License-Identifier: GPL-3.0-or-later
"""Native candidate integration against the shared C++ ABI6 and AOT router.

Synthetic test only: does not supply the legacy engine's mapping lifecycle
or system/exception contracts and does not authorize a production manifest.
"""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from emit_c import generate
from test_emit_c import image


class CandidateRouterTests(unittest.TestCase):
    def test_two_real_candidate_dsos_and_cpp_router(self):
        # main: BLR X1; ADD X0,X0,#1; BR X2
        # sdk: ADD X0,X0,#2; RET
        main=[0xd63f0020,0x91000400,0xd61f0040]
        sdk=[0x91000800,0xd65f03c0]
        host=r'''
#include "guest_context_abi.h"
#include "aot_dispatch.h"
#include <array>
#include <atomic>
#include <cassert>
#include <cstdint>
#include <dlfcn.h>
using namespace KartRuntime;
using D=AotDispatch;

struct Module {
    void* lib;
    D::Lookup lookup;
    D::Block slice;
    uint32_t* generation;
    uint64_t base, lo, end;
    const uint64_t* reported_base;
    template<class T> T symbol(const char* name) const {
        auto p=reinterpret_cast<T>(dlsym(lib,name));assert(p);return p;
    }
    Module(const char* path,uint64_t address):lib(dlopen(path,RTLD_NOW|RTLD_GLOBAL)),base(address){
        assert(lib);
        assert(symbol<unsigned(*)()>("recomp_image_abi")()==6);
        assert(symbol<unsigned(*)()>("recomp_image_features")()==3);
        lookup=symbol<D::Lookup>("recomp_image_lookup");
        slice=symbol<D::Block>("recomp_image_run_slice");
        generation=symbol<uint32_t*(*)(uint32_t,uint64_t*,uint64_t*,const uint64_t**)>
            ("recomp_image_guard_gen_v1")(2,&lo,&end,&reported_base);
        assert(generation&&reported_base&&lo==0);
        assert(symbol<unsigned(*)(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t)>
            ("recomp_image_fastmem_v1")(12,5,UINT64_MAX-3,872,880));
        assert(symbol<unsigned(*)(unsigned)>("recomp_image_guard_v2")(2)==2);
        symbol<void(*)(uint64_t)>("recomp_image_set_base")(base);
        assert(*reported_base==base&&lookup(base));
        invalidate(1);
    }
    void invalidate(uint32_t value) { std::atomic_ref<uint32_t>(*generation).store(value,std::memory_order_release); }
    ~Module(){dlclose(lib);}
};
struct Text {
    std::array<uint32_t,3> main{0xd63f0020,0x91000400,0xd61f0040};
    std::array<uint32_t,2> sdk{0x91000800,0xd65f03c0};
    unsigned reads=0;
    static uint64_t load(void* p,uint64_t va,uint32_t size) {
        auto& t=*static_cast<Text*>(p);assert(size==0&&!(va&3));++t.reads;
        if(va>=0x10000&&va<0x1000c)return (UINT64_C(1)<<32)|t.main[(va-0x10000)/4];
        if(va>=0x30000&&va<0x30008)return (UINT64_C(1)<<32)|t.sdk[(va-0x30000)/4];
        return 0;
    }
};
int main(int argc,char** argv){
    assert(argc==3);
    Module main(argv[1],0x10000),sdk(argv[2],0x30000);
    assert(main.end==12&&sdk.end==8);
    assert(!main.lookup(sdk.base)&&!sdk.lookup(main.base));
    D dispatch;
    const std::array modules{
        D::Module{12,sdk.base+sdk.lo,sdk.end-sdk.lo,sdk.lookup,sdk.slice},
        D::Module{1,main.base+main.lo,main.end-main.lo,main.lookup,main.slice}};
    assert(dispatch.Configure((1u<<1)|(1u<<12),modules)==D::Setup::Ready);
    Text text;RecompHostMem mem{};mem.user=&text;mem.load=Text::load;
    auto context=[&](uint64_t target){
        GuestContextView c{};c.pc=main.base;c.x[1]=target;c.x[2]=0x50000;
        c.pending_svc=UINT64_MAX;c.chain_budget=5;c.host_mem=&mem;return c;
    };
    auto run=[&](GuestContextView& c){
        while(c.chain_budget>0&&!c.halted&&c.pending_svc==UINT64_MAX){
            auto r=dispatch.Resolve(c.pc);
            if(r.status!=D::Status::Found){c.halted=2;return;}
            int before=c.chain_budget;r.slice(&c);assert(c.chain_budget<before||c.halted);
        }
    };
    auto a=context(sdk.base);run(a);
    assert(a.x[0]==3&&a.x[30]==0x10004&&a.pc==0x50000&&!a.halted&&!a.chain_budget);
    assert(text.reads==5);
    a=context(sdk.base);run(a);assert(a.x[0]==3&&!a.halted&&text.reads==5);
    // Guard generation changes invalidate only the affected module.
    text.sdk[0]^=1;sdk.invalidate(2);
    a=context(sdk.base);run(a);
    assert(a.halted==2&&a.pc==sdk.base&&a.x[0]==0&&a.chain_budget==4&&text.reads==6);
    text.sdk[0]^=1;sdk.invalidate(3);
    a=context(sdk.base);run(a);assert(a.x[0]==3&&!a.halted&&text.reads==8);
    for(auto bad:{UINT64_C(0),UINT64_C(0x30001),UINT64_C(0x30008),UINT64_C(0x20000)}){
        a=context(bad);run(a);
        assert(a.halted==2&&a.pc==bad&&a.x[0]==0&&a.chain_budget==4);
    }
}
'''
        runtime=Path(__file__).resolve().parents[1]/'runtime/kart_runtime'
        for cc,cxx in (('gcc','g++'),('clang','clang++')):
            if not shutil.which(cc) or not shutil.which(cxx):continue
            with self.subTest(cc=cc),tempfile.TemporaryDirectory() as tmp:
                p=Path(tmp)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'),p/'aot_context.h')
                for name,words in (('main',main),('sdk',sdk)):
                    source=p/(name+'.c');source.write_text(generate(image(words),production_candidate=True,local_chains=True)[0])
                    subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-fPIC','-shared',
                                    '-fvisibility=hidden',str(source),'-o',str(p/(name+'.so'))],check=True)
                source=p/'host.cpp';source.write_text(host)
                subprocess.run([cxx,'-std=c++20','-O2','-Wall','-Wextra','-Werror','-I',str(runtime),
                                str(source),'-ldl','-o',str(p/'host')],check=True)
                subprocess.run([str(p/'host'),str(p/'main.so'),str(p/'sdk.so')],check=True)


if __name__=='__main__':unittest.main()
