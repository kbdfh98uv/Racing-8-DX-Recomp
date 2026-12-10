# SPDX-License-Identifier: GPL-3.0-or-later
"""Precise generated alignment faults against the actual host mailbox."""
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from emit_c import generate
from test_emit_c import image


class AtomicAlignmentTests(unittest.TestCase):
    def test_alignment_event_no_memory_access_or_retirement(self):
        # Independent instruction templates, 8/16/32/64-bit scalar and pairs.
        forms = [(op, word | (k << 30), 1 << k)
                 for op, word in ((8, 0x085f7c20), (8, 0x085ffc20),
                                  (9, 0x08027c20), (9, 0x0802fc20),
                                  (10, 0x08dffc20), (11, 0x089ffc20))
                 for k in range(1, 4)]
        forms += [(op, word | (k << 30), 8 << k)
                  for op, word in ((8, 0x887f0440), (8, 0x887f8440),
                                   (9, 0x88230440), (9, 0x88238440))
                  for k in range(2)]
        words = [w for _, w, _ in forms]
        code, graph = generate(image(words + [0xd65f03c0]),
                               production_candidate=True, guest_cpu='cortex-a57',
                               candidate_system_events=True, full_text_candidates=True)
        self.assertEqual(graph['candidate_required_features'], 131)
        fixture = r'''
#include "guest_context_abi.h"
#include "system_event_host.h"
#include <cassert>
#include <cstring>
using namespace KartRuntime;
using E=SystemEventHost;
extern "C" {
unsigned recomp_image_system_events_v1(unsigned,unsigned(*)(void*,unsigned,uint64_t,uint32_t,uint64_t));
uint32_t* recomp_image_guard_gen_v1(uint32_t,uint64_t*,uint64_t*,const uint64_t**);
unsigned recomp_image_fastmem_v1(uint32_t,uint32_t,uint64_t,uint32_t,uint32_t);
unsigned recomp_image_guard_v2(unsigned);
void recomp_image_set_base(uint64_t);
void recomp_image_run_slice(void*);
}
struct Form {unsigned op,word,size;};
static const Form forms[]={FORMS};
struct Host {
    E events{{nullptr,nullptr,nullptr}};
    unsigned callbacks=0, response=2;
    static uint64_t Read(void*,uint64_t pc,uint32_t size){
        assert(!size&&pc>=0x10000&&(pc-0x10000)/4<sizeof(forms)/sizeof(forms[0]));
        return (UINT64_C(1)<<32)|forms[(pc-0x10000)/4].word;
    }
    static unsigned Event(void* u,unsigned op,uint64_t pc,uint32_t word,uint64_t address){
        auto& h=*static_cast<Host*>(u);++h.callbacks;
        if(h.response!=2)return h.response;
        return static_cast<unsigned>(h.events.Dispatch(op,pc,word,address));
    }
};
int main(){
    Host h;RecompHostMem mem{};mem.user=&h;mem.load=Host::Read;
    uint64_t lo,end;const uint64_t* base;
    assert(recomp_image_guard_gen_v1(2,&lo,&end,&base));
    assert(recomp_image_fastmem_v1(12,5,UINT64_MAX-3,872,880));
    assert(recomp_image_guard_v2(2)==2);
    recomp_image_set_base(0x10000);
    assert(recomp_image_system_events_v1(1,Host::Event));
    for(unsigned i=0;i<sizeof(forms)/sizeof(forms[0]);++i){
        const auto f=forms[i];const uint64_t pc=0x10000+4*i;
        // Refuse aligned addresses and mismatched op/word independently.
        assert(h.events.Dispatch(f.op,pc,f.word,0x2000)==E::Status::Rejected);
        assert(h.events.Dispatch(f.op,pc,0xd503201f,0x2001)==E::Status::Rejected);
        for(unsigned offset=1;offset<f.size;++offset){
            const uint64_t addr=0x2000+offset;
            for(unsigned response:{0u,1u,2u,3u}){
                h.response=response;
                GuestContextView c{};c.pc=pc;c.pending_svc=UINT64_MAX;c.chain_budget=1;c.host_mem=&mem;
                for(unsigned r=0;r<32;++r)c.x[r]=0x123456789abcdef0+r;
                c.x[(f.word>>5)&31]=addr;c.n=1;c.c=1;c.fpsr=0x8000010;
                auto want=c;want.chain_budget=0;want.halted=response==2?5:2;
                const auto before=h.callbacks;
                recomp_image_run_slice(&c);
                assert(std::memcmp(&c,&want,sizeof(c))==0&&h.callbacks==before+1);
                const auto event=h.events.Take();
                if(response==2){assert(event&&event->kind==E::FaultKind::Alignment&&
                    static_cast<unsigned>(event->operation)==f.op&&event->pc==pc&&
                    event->word==f.word&&event->address==addr);}
                else assert(!event);
            }
        }
    }
    assert(h.events.Dispatch(10,0x10000,0x08dffc20,0x2001)==E::Status::Rejected);
    assert(h.events.Dispatch(8,0x10000,0x887f0040,0x2001)==E::Status::Rejected);
    assert(h.events.Dispatch(9,0x10000,0x88200440,0x2001)==E::Status::Rejected);
}
'''.replace('FORMS', ','.join('{%d,0x%08xu,%d}' % f for f in forms))
        root = Path(__file__).resolve().parents[1]
        for cc, cxx in (('gcc', 'g++'), ('clang', 'clang++')):
            if not shutil.which(cc) or not shutil.which(cxx):
                continue
            with self.subTest(cc=cc), tempfile.TemporaryDirectory() as tmp:
                p = Path(tmp)
                (p/'image.c').write_text(code)
                (p/'host.cpp').write_text(fixture)
                shutil.copyfile(Path(__file__).with_name('aot_context.h'), p/'aot_context.h')
                subprocess.run([cc, '-std=c11', '-O2', '-Wall', '-Wextra', '-Werror', '-c',
                                str(p/'image.c'), '-o', str(p/'image.o')], check=True)
                subprocess.run([cxx, '-std=c++20', '-O2', '-Wall', '-Wextra', '-Werror',
                                '-I'+str(root/'runtime/kart_runtime'), str(p/'host.cpp'),
                                str(p/'image.o'), '-o', str(p/'fixture')], check=True)
                subprocess.run([str(p/'fixture')], check=True)


if __name__ == '__main__':
    unittest.main()
