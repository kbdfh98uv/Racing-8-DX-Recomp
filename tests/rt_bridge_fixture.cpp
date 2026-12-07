#include "core/arm/recomp/graphics/RenderTargetBudget.h"
#include <array>
#include <atomic>
#include <cassert>
#include <cstdlib>
#include <cstring>
#include <functional>
#include <map>
#include <mutex>
#include <span>
#include <vector>
using u8=std::uint8_t; using u32=std::uint32_t; using u64=std::uint64_t;
static unsigned log_calls = 0;
template<class... Args> void TestLog(Args&&...) { ++log_calls; }
#define LOG_INFO(channel, ...) TestLog(__VA_ARGS__)
namespace Core {
struct Memory {
    std::array<u8,0x4000> bytes{};
    unsigned writes{};
    bool IsValidVirtualAddressRange(u64 at,u64 len) const {return at<=bytes.size()&&len<=bytes.size()-at;}
    u32 Read32(u64 at) const {assert(IsValidVirtualAddressRange(at,4));u32 v;std::memcpy(&v,bytes.data()+at,4);return v;}
    std::uint16_t Read16(u64 at) const {assert(IsValidVirtualAddressRange(at,2));std::uint16_t v;std::memcpy(&v,bytes.data()+at,2);return v;}
    void Write32(u64 at,u32 v){assert(IsValidVirtualAddressRange(at,4));std::memcpy(bytes.data()+at,&v,4);++writes;}
};
struct System {Memory mem;Memory& ApplicationMemory(){return mem;}};
namespace NvnHost { bool Exclusive(){return true;} }
namespace RecompHooks {
struct HookContext {u64* x;u64& pc;System& system;};
using Hook=std::function<bool(HookContext&)>;
using Return=std::function<void(HookContext&)>;
std::map<u64,Hook> hooks;
std::map<u64,Return> traps;
u64 next=0xffff000000000000ULL;
void Install(u64 at,Hook fn){assert(hooks.emplace(at,std::move(fn)).second);}
void TrapReturn(HookContext& ctx,Return fn){ctx.x[30]=next++;traps.emplace(ctx.x[30],std::move(fn));}
void Hit(u64 at,HookContext& ctx){ctx.pc=at;assert(!hooks.at(at)(ctx));}
void ReturnTo(u64 trap,HookContext& ctx){auto node=traps.extract(trap);assert(!node.empty());node.mapped()(ctx);}
}
namespace NativeGameFns { namespace {
using RecompHooks::HookContext;
bool Flag(const char* key){const char* s=std::getenv(key);return s&&std::strcmp(s,"1")==0;}
} }
}
#include "rt_bridge.inc"
namespace R=Core::NativeGameFns::RenderTargetBudget;
namespace H=Core::RecompHooks;
int main(int argc,char** argv){
    assert(argc==2);
    const unsigned mode=std::strcmp(argv[1],"default")==0 ? 540u : R::Mode(argv[1]);
    const bool bad=std::strcmp(argv[1],"bad")==0;
    std::vector<u8> image(R::RequiredImageSize);
    const auto put=[&](u64 at,u32 w){std::memcpy(image.data()+at,&w,4);};
    for(const auto& c:R::CandidateCalls)put(c.site,c.word);
    put(R::SizingEntry,0xd10283ff);put(0x680b30,0xf90043f3);put(0x680b34,0xa9097bfd);
    put(0x680b48,0xaa0003f3);put(0x680b64,0xd63f0000);put(R::StrideSite,0x79401268);
    put(0x680b8c,0xb9006e68);put(R::SizingCall,0x9400001d);put(R::InitCall,0x94013046);
    put(R::WidthLoad,0x79401281);put(R::HeightLoad,0x79401681);
    put(R::WidthReturn-4,0xd63f0000);put(R::HeightReturn-4,0xd63f0000);
    if(bad)put(R::SizingEntry,0);
    constexpr u64 base=0x100000000ULL;
    Core::NativeGameFns::InstallInternalTargetHooks(image,base);
    assert(Core::NativeGameFns::InternalTargetMode()==mode);
    assert(log_calls == 0);
    if(!mode){assert(H::hooks.empty());return 0;}
    assert(H::hooks.size()==5&&H::hooks.contains(base+R::SizingEntry)&&!H::hooks.contains(base+R::StrideSite));
    Core::System system;u64 regs[32]{};u64 pc{};H::HookContext ctx{regs,pc,system};
    constexpr u64 desc=0x1000, sb=0x2000, ib=0x3000;
    auto& mem=system.mem;
    const auto initial=1920u|(1080u<<16);mem.Write32(desc+8,initial);
    mem.Write32(desc+4,0xabcdef01);mem.Write32(desc+12,0xdeadbeef);
    regs[0]=desc;regs[31]=0x8000;regs[30]=base+0x9000;
    H::Hit(base+R::SizingEntry,ctx);assert(mem.Read32(desc+8)==initial&&H::traps.empty());
    regs[30]=base+0x714b00;H::Hit(base+0x64a59c,ctx);const auto wrapper=regs[30];
    regs[31]-=0x100;regs[30]=base+0x9900;
    const auto writes=mem.writes;H::Hit(base+R::SizingEntry,ctx);const auto sizing=regs[30];
    const auto expected=R::Plan(mode,0x714afc,{1920,1080});
    assert(mem.Read16(desc+8)==expected.to.width&&mem.Read16(desc+10)==expected.to.height);
    assert(mem.Read32(desc+4)==0xabcdef01&&mem.Read32(desc+12)==0xdeadbeef&&mem.writes==writes+1);
    H::Hit(base+R::SizingEntry,ctx);assert(regs[30]==sizing&&mem.writes==writes+1); // duplicate dispatch
    // Model the original guest stride/storage calculation, not real NVN.
    const auto stride=mem.Read16(desc+8)*4u;const auto storage=stride*mem.Read16(desc+10);
    mem.Write32(desc+0x6c,stride);
    const auto helper=[&](u64 caller,u64 builder,bool track){
        regs[0]=desc;regs[1]=builder;regs[30]=base+caller+4;const auto old=mem.writes;
        H::Hit(base+R::BuilderHelper,ctx);assert(mem.writes==old);
        regs[20]=desc;regs[0]=builder;regs[1]=mem.Read16(desc+8);regs[30]=base+R::WidthReturn;
        assert(Core::NativeGameFns::ScaledSetter(ctx,true)==(track?expected:R::Change{}));
        regs[1]=mem.Read16(desc+10);regs[30]=base+R::HeightReturn;
        assert(Core::NativeGameFns::ScaledSetter(ctx,false)==(track?expected:R::Change{}));
    };
    helper(R::SizingCall,sb,false);mem.Write32(desc+0x14,storage);H::ReturnTo(sizing,ctx);
    assert(regs[30]==base+0x9900&&mem.Read32(desc+0x6c)==stride&&mem.Read32(desc+0x14)==storage);
    H::ReturnTo(wrapper,ctx);assert(regs[30]==base+0x714b00&&H::traps.empty());
    helper(R::InitCall,ib,true);assert(mem.Read32(desc+0x14)==storage);
    assert(mem.Read16(desc+8)==expected.to.width&&mem.Read16(desc+10)==expected.to.height);
    int rect[4]{0,0,1920,1080};assert(R::Rect(expected,rect)&&rect[2]==static_cast<int>(expected.to.width)&&rect[3]==static_cast<int>(expected.to.height));
    // Unrelated wrapper caller must never open a scope.
    regs[0]=0x1100;mem.Write32(0x1108,initial);regs[30]=base+0x9000;
    H::Hit(base+0x64a59c,ctx);H::Hit(base+R::SizingEntry,ctx);assert(mem.Read32(0x1108)==initial&&H::traps.empty());
    assert(log_calls == 0);
}
