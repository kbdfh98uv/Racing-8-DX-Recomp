# SPDX-License-Identifier: GPL-3.0-or-later
import subprocess
import tempfile
import unittest
from pathlib import Path

class FastMemoryTest(unittest.TestCase):
    def test_permission_cache_matches_exact_mapping(self):
        source=r"""
#include "experimental_runner.cpp"
#include <cassert>
int main(){
 constexpr uint64_t base=0x10000,size=0x10000;
 std::array<uint8_t,size> bytes{};
 // RX-like read-only page, partial page, contiguous multi-page RW, hole.
 std::array<Region,4> r{{{base,0x1000,1},{base+0x1800,0x400,3},
                         {base+0x3000,0x3000,3},{base+0x7000,0x1000,1}}};
 GuestContextView ctx{};
 Memory m{&ctx,bytes.data(),base,size,std::span(r),0,0,0,0,{}};
 m.InitPages();
 assert(m.permissions.size()==16);
 assert(m.permissions[0]==1&&m.permissions[1]==0&&m.permissions[3]==3);
 for(uint64_t address=base-8;address<base+size+8;++address)
   for(uint32_t n:{1,2,4,8})for(unsigned p:{1,2})
     assert(m.allowed(address,n,p)==m.contains(address,n,p));
 assert(!m.allowed(UINT64_MAX,8,1));
 m.heap_base=base+0x9000;m.SetHeap(0x3000);
 assert(m.allowed(base+0x9000,8,2));assert(m.allowed(base+0xbff8,8,2));
 m.SetHeap(0x1000);assert(!m.allowed(base+0xa000,8,1));
 m.SetHeap(0);assert(!m.allowed(base+0x9000,8,1));
 Store(&m,base+0x3000,8,42);assert(Load(&m,base+0x3000,8)==42);
 assert(ExclusiveLoad(&m,base+0x3000,8)==42);
 Store(&m,base+0x4000,8,1);
 assert(ExclusiveStore(&m,base+0x3000,8,43)==1);
 assert(Load(&m,base+0x3000,8)==42);
 Store(&m,base,8,99);assert(ctx.halted==2&&bytes[0]==0);
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp);(p/'test.cpp').write_text(source)
            inc=Path(__file__).resolve().parents[1]/'runtime/kart_runtime'
            subprocess.run(['c++','-std=c++20','-O2','-Wall','-Wextra','-Werror','-I',str(inc),str(p/'test.cpp'),'-o',str(p/'test')],check=True)
            subprocess.run([str(p/'test')],check=True)
if __name__=='__main__':unittest.main()
