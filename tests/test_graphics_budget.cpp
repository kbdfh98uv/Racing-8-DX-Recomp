// SPDX-License-Identifier: GPL-3.0-or-later
#include "core/arm/recomp/graphics/GraphicsBudget.h"
#include "core/arm/recomp/graphics/RenderTargetBudget.h"
#include <cassert>
using namespace Core::NativeGameFns::GraphicsBudget;
namespace RT = Core::NativeGameFns::RenderTargetBudget;
int main() {
    const Words base{1,0x3f000000,0x3f000000,0x3f000000,0x3f800000,
        1920,1080,0x100,0x280000,0x80000,0x1000,0x1000000,0,0xffffffff,
        0x40000,0x10000,0,0x212c,2};
    for (bool queue : {false,true}) for (bool dbl : {false,true}) {
        auto w=base;
        assert(Apply(w,queue,dbl));
        assert(w[Width]==1280 && w[Height]==720);
        assert(w[Flags]==(dbl?0u:0x100u));
        assert(MainPoolBytes(w[Staging])==0x141000);
        assert(w[Scratch]==0x40000 && w[PoolUnits]==2048);
        assert(w[QueueCommand]==(queue?0x20000:0x40000));
        assert(w[QueueControl]==(queue?0x8000:0x10000));
        for(unsigned i=0;i<w.size();++i)
            if(i!=Width && i!=Height && i!=Flags && i!=Staging && i!=Scratch &&
               i!=PoolUnits && i!=QueueCommand && i!=QueueControl) assert(w[i]==base[i]);
        auto reduced=w; assert(!Apply(w,queue,dbl) && w==reduced);
    }
    for(unsigned i=0;i<base.size();++i) {
        auto w=base; w[i]^=1; auto before=w;
        assert(!Apply(w,true) && w==before);
    }
    auto hd=base; hd[Width]=1280; hd[Height]=720;
    assert(Apply(hd,false) && hd[Flags]==0);
    assert(RT::Mode("720")==720 && RT::Mode("540")==540 && RT::Mode("0")==0 && RT::Mode("bad")==0);
    for (auto site : {0x71343cULL,0x713440ULL,0xad476cULL,0xad4770ULL,0xad4774ULL,0xad4778ULL}) {
        for (unsigned mode : {720u,540u}) {
            RT::Extent e{1920,1080};
            assert(RT::Scale(mode,site,0xd63f0100,true,e));
            assert(e.width==(mode==720?1280u:960u) && e.height==mode);
            assert(!RT::Scale(mode,site,0xd63f0100,true,e));
        }
    }
    for (auto site : {0ULL,0x624db4ULL,0xac1590ULL,0x674b0cULL,0x713704ULL,0xad47c4ULL}) {
        RT::Extent e{1920,1080};
        assert(!RT::Scale(720,site,0xd63f0100,true,e) && e.width==1920);
    }
    RT::Extent e{1920,1080};
    assert(!RT::Scale(0,0x71343c,0xd63f0100,true,e));
    assert(!RT::Scale(720,0x71343c,0xd503201f,true,e));
    assert(!RT::Scale(720,0x71343c,0xd63f0100,false,e));
    assert(e.width==1920 && e.height==1080);
    RT::Extent shadow{512,512};
    assert(!RT::Scale(720,0x71343c,0xd63f0100,true,shadow));
}
