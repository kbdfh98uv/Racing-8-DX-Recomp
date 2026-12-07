#include "suyu_cmd/native_gpu/low_spec_effects.h"
#include <cassert>
#include <cmath>
using namespace KartRecomp::LowSpec;
int main() {
    static_assert(ParseEffects(nullptr)==Effects::Minimum);
    static_assert(ParseEffects("medium")==Effects::Medium);
    static_assert(ParseEffects("bad")==Effects::Original);
    static_assert(BloomCandidate(480,272,5,1,1,1,true));
    static_assert(!BloomCandidate(480,272,1,1,1,1,true));
    static_assert(!BloomCandidate(480,272,5,1,1,1,false));
    static_assert(!BloomCandidate(480,272,5,4,1,1,true));
    static_assert(!BloomCandidate(480,272,5,1,1,4,true));
    static_assert(BloomMultiplier(Effects::Minimum,1,1,5)==0.5f);
    static_assert(BloomMultiplier(Effects::Medium,1,1,5)==0.75f);
    static_assert(BloomMultiplier(Effects::Original,1,1,5)==1);
    for (unsigned levels=1; levels<=9; ++levels)
      for (float wide:{0.5f,1.0f,1.5f})
        for (unsigned i=1;i<=200;++i) {
            const float scale=i/100.0f;
            const float factor=BloomMultiplier(Effects::Minimum,scale,wide,levels);
            assert(factor>=0.5f && factor<=1.0f);
            const float shortest=std::min(272.0f,480.0f*wide)*scale;
            if (shortest>=float(1u<<(levels-1)))
                assert(shortest*factor+0.001f>=float(1u<<(levels-1)));
        }
}
