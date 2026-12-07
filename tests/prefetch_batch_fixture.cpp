// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <array>
#include <atomic>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <thread>
#include <unordered_set>
#include <vector>
#include "src/suyu_cmd/native_gpu/low_spec_parallel.h"
using u32=std::uint32_t; using u64=std::uint64_t;
namespace LowSpec=KartRecomp::LowSpec;
namespace Tegra::Texture { struct TICEntry { u64 id; }; }
namespace fmt {template<class... A> void print(A&&...) {}}
template<class... A> void Log(A&&...) {}
#define LOG_INFO(category, ...) Log(__VA_ARGS__)
constexpr int VK_FORMAT_UNDEFINED=0;
struct DecodedTexture {
    std::vector<unsigned char> output;
    int status=0;
    struct { int format=1; struct {unsigned width=16,height=16;} size; struct {int levels=1;} resources; } info;
};
struct SampledTexture {bool ok=true; int format=1;};
struct Backend {
    std::unordered_set<u64> deferred_keys;
    std::map<u64,SampledTexture> sampled;
    std::vector<u64> order;
    std::array<std::atomic<unsigned>,256> decoded{};
    unsigned frames=0,textures_deferred_frames=0;
    int scenario=0;
    static u32 BoundedMemorySetting(const char* value,u32 fallback,u32 limit) {
        if(!value)return fallback;
        auto n=std::strtoul(value,nullptr,10); return n&&n<=limit?static_cast<u32>(n):fallback;
    }
    bool Hit(u64 id) const {return scenario==1 || (scenario==2 && id%3==0);}
    bool TakePredecoded(u64 key,const Tegra::Texture::TICEntry& tic,DecodedTexture& out) {
        assert(key==tic.id && out.output.empty());
        if(!Hit(key))return false;
        out.output.assign(257,static_cast<unsigned char>(key)); return true;
    }
    DecodedTexture DecodeTexture(const Tegra::Texture::TICEntry& tic) {
        assert(!Hit(tic.id)); ++decoded[tic.id];
        DecodedTexture d; d.output.assign(257,static_cast<unsigned char>(tic.id));return d;
    }
    SampledTexture CreateTexture(const Tegra::Texture::TICEntry& tic,DecodedTexture& d) {
        assert(d.output.size()==257);
        for(auto v:d.output)assert(v==static_cast<unsigned char>(tic.id));
        order.push_back(tic.id);return {tic.id%5!=0,tic.id%5==0?VK_FORMAT_UNDEFINED:1};
    }
/* PATCHED_PREFETCH */
};
int main(){
    for(int mode=0;mode<3;++mode)for(unsigned n=2;n<=129;++n){
        Backend b;b.scenario=mode;
        std::vector<std::pair<u64,Tegra::Texture::TICEntry>> jobs;
        for(u64 i=1;i<=n;++i)jobs.push_back({i,{i}});
        b.PrefetchTextures(jobs);
        assert(b.order.size()==n&&b.sampled.size()==n&&b.deferred_keys.empty());
        for(u64 i=1;i<=n;++i){assert(b.order[i-1]==i);assert(b.decoded[i]==(b.Hit(i)?0u:1u));}
    }
}
