// SPDX-License-Identifier: GPL-3.0-or-later
#include "src/suyu_cmd/native_gpu/low_spec_shader_modules.h"
#include <cassert>
#include <atomic>
#include <thread>
#include <vector>
#include <iostream>
using Cache=KartRecomp::LowSpec::ShaderModuleReuse<unsigned>;
using VkShaderModule=unsigned;
using u32=std::uint32_t;
struct ConstBackend {
    /* EXACT_CACHE_MEMBER */
    template<class Create>
    VkShaderModule Acquire(const std::vector<u32>& code, bool enabled, std::size_t& token, Create create) const {
        return shader_module_reuse.Acquire(code,enabled,token,create);
    }
    template<class Destroy>
    void Release(VkShaderModule handle,std::size_t token,Destroy destroy) {
        shader_module_reuse.Release(handle,token,destroy);
    }
};
int main(){
    using KartRecomp::LowSpec::NormalizeDepthKey;
    for(unsigned raw=0;raw<65536;++raw){
        assert(NormalizeDepthKey(false,raw,true)==0);
        assert(NormalizeDepthKey(true,raw,false)==(raw&0xF3));
        assert(NormalizeDepthKey(true,raw,true)==((raw&1)?(raw&0xF3):0));
    }
    ConstBackend c;
    unsigned created=0,destroyed=0;
    auto create=[&](){return ++created;};
    auto destroy=[&](unsigned h){assert(h);++destroyed;};
    std::size_t a,b,d;
    const std::vector<uint32_t> code{0x07230203u,1,2,3};
    auto x=c.Acquire(code,true,a,create),y=c.Acquire(code,true,b,create);
    assert(x==y&&a==b&&created==1);
    auto z=c.Acquire({0x07230203u,1,2,4},true,d,create);
    assert(z!=x&&created==2);
    c.Release(x,a,destroy);assert(destroyed==0);
    c.Release(y,b,destroy);assert(destroyed==1);
    c.Release(z,d,destroy);assert(destroyed==2);
    x=c.Acquire(code,false,a,create);assert(a==Cache::Uncached);
    c.Release(x,a,destroy);
    x=c.Acquire(code,true,a,[](){return 0u;});assert(!x&&a==Cache::Uncached);
    std::vector<uint32_t> huge(Cache::MaxWords+1,1);
    x=c.Acquire(huge,true,a,create);assert(a==Cache::Uncached);
    c.Release(x,a,destroy);
    std::vector<std::pair<unsigned,std::size_t>> full;
    for(unsigned i=0;i<Cache::Capacity+1;++i){
        x=c.Acquire({i},true,a,create);full.push_back({x,a});
        assert((a==Cache::Uncached)==(i==Cache::Capacity));
    }
    for(auto [handle,token]:full)c.Release(handle,token,destroy);
    assert(created==destroyed);
    std::atomic<unsigned> concurrent_creates{0},concurrent_destroys{0};
    auto make=[&](){return ++concurrent_creates;};
    auto drop=[&](unsigned){++concurrent_destroys;};
    x=c.Acquire(code,true,a,make);
    std::vector<std::thread> workers;
    for(unsigned j=0;j<8;++j)workers.emplace_back([&]{
        for(unsigned i=0;i<10000;++i){
            std::size_t token;
            auto h=c.Acquire(code,true,token,make);
            assert(h==x&&token==a);
            c.Release(h,token,drop);
        }
    });
    for(auto& t:workers)t.join();
    assert(concurrent_creates==1&&concurrent_destroys==0);
    c.Release(x,a,drop);assert(concurrent_destroys==1);
    std::cout<<"80000 concurrent module acquisitions and capacity tests PASS\n";
}
