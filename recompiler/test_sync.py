# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess
import tempfile
from pathlib import Path
import unittest
class SyncTest(unittest.TestCase):
    def test_native_scheduler_events(self):
        # Native C++ scheduler test: event endpoint permissions, wait order,
        # timeout, cancellation, thread join, handle lifetime, stale handles.
        source=r"""
#include "experimental_scheduler.h"
#include <cassert>
using S=KartRuntime::ExperimentalScheduler;
int main(){
 S s;KartRuntime::GuestContextView ctx{};assert(s.Initialize(ctx,0x1000));
 auto entry=[](uint64_t){return true;};auto stack=entry;
 auto tls=[](unsigned i){return uint64_t(0x1000+i*512);};
 uint32_t handles[2]={};
 auto read=[&](uint64_t addr,uint32_t*out,unsigned n){if(addr!=0x2000||n>2)return false;for(unsigned j=0;j<n;++j)out[j]=handles[j];return true;};
 auto call=[&](unsigned i,uint64_t svc,uint64_t now=0){s.threads[i].context.pending_svc=svc;return s.Dispatch(i,now,entry,stack,tls,read);};
 auto &a=s.threads[0].context;assert(call(0,0x45)==S::Service::Resume);auto wr=a.x[1],rd=a.x[2];
 assert(wr!=rd);a.x[0]=rd;assert(call(0,0x11)==S::Service::Rejected);
 a.x[1]=0x2000;a.x[2]=1;a.x[3]=0;handles[0]=rd;
 assert(call(0,0x18)==S::Service::Resume&&a.x[0]==S::TimedOut);
 a.x[1]=0x3000;a.x[2]=0;a.x[3]=0x4000;a.x[4]=32;a.x[5]=0;
 assert(call(0,8)==S::Service::Resume);auto child=a.x[1];
 a.x[0]=child;assert(call(0,9)==S::Service::Resume);
 a.x[1]=0x2000;a.x[2]=1;a.x[3]=100;
 assert(call(0,0x18)==S::Service::Reschedule);assert(s.threads[0].state==S::State::Waiting);
 auto &b=s.threads[1].context;b.x[0]=rd;assert(call(1,0x16)==S::Service::Rejected);
 b.x[0]=wr;assert(call(1,0x11,5)==S::Service::Resume);
 assert(s.threads[0].state==S::State::Runnable&&a.x[0]==0&&a.x[1]==0);
 b.x[0]=rd;assert(call(1,0x17)==S::Service::Resume&&b.x[0]==0);
 b.x[0]=rd;assert(call(1,0x17)==S::Service::Resume&&b.x[0]==0xfa01);
 a.x[1]=0x2000;a.x[2]=1;a.x[3]=10;
 assert(call(0,0x18,20)==S::Service::Reschedule);s.Wake(29);assert(s.threads[0].state==S::State::Waiting);
 s.Wake(30);assert(a.x[0]==S::TimedOut&&s.threads[0].state==S::State::Runnable);
 a.x[1]=0x2000;a.x[2]=1;a.x[3]=UINT64_MAX;
 assert(call(0,0x18)==S::Service::Reschedule);b.x[0]=1;assert(call(1,0x19)==S::Service::Resume);
 assert(a.x[0]==S::Cancelled&&s.threads[0].state==S::State::Runnable);
 handles[0]=rd;handles[1]=child;a.x[1]=0x2000;a.x[2]=2;a.x[3]=UINT64_MAX;
 assert(call(0,0x18)==S::Service::Reschedule);
 assert(call(1,0xa)==S::Service::Reschedule);assert(a.x[0]==0&&a.x[1]==1);
 a.x[0]=rd;assert(call(0,0x16)==S::Service::Resume);a.x[0]=wr;assert(call(0,0x16)==S::Service::Resume);
 a.x[0]=wr;assert(call(0,0x11)==S::Service::Rejected);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'test.cpp').write_text(source)
            inc=Path(__file__).resolve().parents[1]/'runtime/kart_runtime'
            subprocess.run(['c++','-std=c++20','-O2','-Wall','-Wextra','-Werror','-I',str(inc),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
            subprocess.run([str(p/'test')],check=True)
    def test_translated_event_syscalls(self):
        import struct
        from test_process import fixture
        from build_bundle import build
        from run_bundle import Bundle,compile_runner
        # Assembled with clang --target=aarch64-linux-gnu:
        # create event, save read handle to guest memory, signal, wait,
        # clear event, wait with zero timeout, exit.
        words=(0x14000002,0x1000,0xd40008a1,0xaa0103f4,0xaa0203f5,
               0xb9000275,0xaa1403e0,0xd4000221,0xaa1303e1,0xd2800022,
               0xd2800003,0xd4000301,0xf9000660,0xf9000a61,0xaa1503e0,
               0xd4000241,0xaa1303e1,0xd2800022,0xd2800003,0xd4000301,
               0xf9000e60,0xd40000e1,0xd65f03c0)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);exefs=root/'exefs';exefs.mkdir()
            (exefs/'main').write_bytes(fixture(words))
            build(exefs,root/'bundle');compile_runner(root/'runner.so')
            b=Bundle(exefs,root/'bundle',root/'runner.so')
            c=b.context(budget=100);c.x[19]=b.base+0x2100
            self.assertEqual(b.process(c,quantum=4),1)
            self.assertEqual(struct.unpack_from('<I',b.memory,0x2100)[0],3)
            self.assertEqual(struct.unpack_from('<QQQ',b.memory,0x2108),(0,0,0xea01))
            self.assertEqual(c.chain_budget,79)
if __name__=='__main__':unittest.main()
