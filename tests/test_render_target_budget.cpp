#include "core/arm/recomp/graphics/RenderTargetBudget.h"
#include <cassert>
#include <array>
namespace R=Core::NativeGameFns::RenderTargetBudget;
int main(){
 constexpr R::CallSignature words[]{
  {0x713738,0x97FCDB99,0x64a59c},{0x714afc,0x97FCD6A8,0x64a59c},
  {0xad47c4,0x97EDD9A2,0x64ae4c},{0xac162c,0x97EF0464,0x6827bc},
  {0xac184c,0x97EF03DC,0x6827bc},{0x680b90,0x9400001d,0x680c04},
  {0x634aec,0x94013046,0x680c04},{0x680c8c,0x79401281,0},
  {0x680ca4,0x79401681,0},
 };
 auto read=[&](std::uint64_t at){for(const auto& w:words)if(w.site==at)return w.word;return 0u;};
 assert(R::MatchesSignatures(read));
 for(const auto& w:words){
  if(w.target)assert(R::BlTarget(w.site,w.word)==w.target);
  // Reject all single-bit corruptions, including wrong load base/offset.
  for(unsigned bit=0;bit<32;++bit){
   auto damaged=[&](std::uint64_t at){return read(at)^(at==w.site?(1u<<bit):0u);};
   assert(!R::MatchesSignatures(damaged));
  }
 }
 for(auto site:std::array<unsigned,5>{0x713738,0x714afc,0xad47c4,0xac162c,0xac184c}){
  auto c=R::Plan(720,site,{1920,1080}); assert((c.to==R::Extent{1280,720}));
  assert(R::SetterMatches(c,true,1280)&&R::SetterMatches(c,false,720));
  assert(!R::SetterMatches(c,true,128)&&!R::SetterMatches(c,false,128));
  assert(!R::Active(R::Plan(720,site,{128,128})));
  auto w=0x94000000u | (static_cast<unsigned>((0x680c04-static_cast<int>(site))/4)&0x3ffffffu);
  assert(R::MatchesCandidateCall(site,read(site))&&!R::MatchesCandidateCall(site,w));
 }
 assert(!R::Active(R::Plan(720,0x663ae0,{1920,1080})));
 assert(!R::Active(R::Plan(720,0x624db4,{1920,1080})));
 assert((R::Plan(540,0x714afc,{960,540}).to==R::Extent{480,270}));
 // The 540p full extent is also an original half extent: dimensions alone
 // cannot prove that a descriptor has not already been scaled.
 auto first=R::Plan(540,0x714afc,{1920,1080});
 assert(R::Active(R::Plan(540,0x714afc,first.to)));
 auto c=R::Plan(720,0x713738,{1920,1080}); R::Binding b; b.Add(c);b.Add(c);assert(b.Get()==c);
 int r[4]{0,0,1920,1080};assert(R::Rect(b.Get(),r)&&r[2]==1280&&r[3]==720); assert(!R::Rect(b.Get(),r));
 int p[4]{300,150,900,450}; assert(!R::Rect(c,p)); assert(R::Rect(c,p,true)&&p[0]==200&&p[1]==100&&p[2]==600&&p[3]==300);
 b.Add({});assert(!R::Active(b.Get()));int n[4]{0,0,512,512};assert(!R::Rect(b.Get(),n));
 R::Binding mixed;mixed.Add(c);mixed.Add(R::Plan(540,0xad47c4,{1920,1080}));assert(!R::Active(mixed.Get()));
}
