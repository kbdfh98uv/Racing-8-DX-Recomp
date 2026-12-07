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
  {0x680ca4,0x79401681,0},{0x680b2c,0xd10283ff,0},
  {0x680b30,0xf90043f3,0},{0x680b34,0xa9097bfd,0},
  {0x680b48,0xaa0003f3,0},{0x680b68,0x79401268,0},
  {0x680b8c,0xb9006e68,0},
 };
 // BLR register and stride-store position are synthetic fixture choices;
 // only the instruction class and unique bounded store are asserted.
 auto read=[&](std::uint64_t at){for(const auto& w:words)if(w.site==at)return w.word;
  return at==0x680b64||at==R::WidthReturn-4||at==R::HeightReturn-4?0xd63f0000u:0u;};
 assert(R::MatchesSignatures(read));
 for(const auto& w:words){
  if(w.target)assert(R::BlTarget(w.site,w.word)==w.target);
  for(unsigned bit=0;bit<32;++bit){
   auto damaged=[&](std::uint64_t at){return read(at)^(at==w.site?(1u<<bit):0u);};
   assert(!R::MatchesSignatures(damaged));
  }
 }
 for(auto at:std::array<std::uint64_t,3>{0x680b64,R::WidthReturn-4,R::HeightReturn-4}){
  assert(!R::MatchesSignatures([&](std::uint64_t pc){return pc==at?0u:read(pc);}));
 }
 assert(!R::MatchesSignatures([&](std::uint64_t pc){return pc==0x680b88?0xb9006e68u:read(pc);}));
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
 // Exercise all five routes in both modes with separate builder addresses
 // for sizing and initialization. The second helper must only tag, never write.
 for(unsigned mode:{720u,540u}) for(const auto& call:R::CandidateCalls){
  R::Ledger ledger; constexpr std::uintptr_t owner=1, other=2;
  constexpr std::uint64_t desc=0x1000, sp=0x8000, sizing=0x2000, init=0x3000;
  assert(!ledger.Prepare(owner,sp,mode,desc,{1920,1080}).write);
  auto scope=ledger.Begin(owner,call.site,sp); assert(scope);
  assert(!ledger.Prepare(other,sp,mode,desc,{1920,1080}).write);
  assert(!ledger.Prepare(owner,sp+4,mode,desc,{1920,1080}).write);
  assert(!ledger.Prepare(owner,sp,mode,desc,{128,128}).write);
  auto d=ledger.Prepare(owner,sp-0x100,mode,desc,{1920,1080}); assert(d.write);
  const auto to=d.change.to;
  assert(!R::Active(ledger.Prepare(owner,sp-0x100,mode,desc,to).change));
  ledger.BeginHelper(owner,desc,sizing,to,0,true);
  assert(!R::Active(ledger.Setter(owner,desc,sizing,true,to.width)));
  assert(!R::Active(ledger.Setter(owner,desc,sizing,false,to.height)));
  ledger.FinishSizing(d.ticket,to,to.width*to.height*4);
  auto repeat=ledger.Prepare(owner,sp-0x100,mode,desc,to);
  assert(!repeat.write&&repeat.change==d.change);
  ledger.BeginHelper(owner,desc,sizing,to,0,true);
  ledger.Setter(owner,desc,sizing,true,to.width);ledger.Setter(owner,desc,sizing,false,to.height);
  ledger.FinishSizing(repeat.ticket,to,to.width*to.height*4);
  ledger.End(owner,scope); // init may be called after wrapper return
  ledger.BeginHelper(owner,desc,init,to,1,false);
  assert(!R::Active(ledger.Setter(owner,desc,init,true,to.width)));
  ledger.BeginHelper(other,desc,init,to,to.width*to.height*4,false);
  assert(!R::Active(ledger.Setter(other,desc,init,true,to.width)));
  ledger.BeginHelper(owner,desc,init,to,to.width*to.height*4,false);
  assert(!R::Active(ledger.Setter(owner,desc,init+8,true,to.width)));
  ledger.BeginHelper(owner,desc,init,to,to.width*to.height*4,false);
  assert(ledger.Setter(owner,desc,init,true,to.width)==d.change);
  assert(ledger.Setter(owner,desc,init,false,to.height)==d.change);
  assert(!R::Active(ledger.Setter(owner,desc,init,false,to.height)));
  auto next=ledger.Begin(owner,call.site,sp);
  assert(!ledger.Prepare(owner,sp-0x100,mode,desc,to).write);
  ledger.BeginHelper(owner,desc,init,to,to.width*to.height*4,false);
  assert(!R::Active(ledger.Setter(owner,desc,init,true,to.width)));
  auto fresh=ledger.Prepare(owner,sp-0x100,mode,desc,{1920,1080}); assert(fresh.write);
  ledger.FinishSizing(d.ticket,to,1); // stale return cannot publish new provenance
  ledger.BeginHelper(owner,desc,init,to,1,false);
  assert(!R::Active(ledger.Setter(owner,desc,init,true,to.width)));
  ledger.Cancel(fresh.ticket);
  ledger.End(owner,next);
 }
 // Half-sized target and 540p collision at the same address.
 R::Ledger half; auto h=half.Begin(1,0x714afc,0x8000);
 auto d=half.Prepare(1,0x7000,540,0x1000,{960,540});
 assert((d.write&&d.change.to==R::Extent{480,270}));
 half.End(1,h);
 R::Ledger missing; auto m=missing.Begin(1,0xac162c,0x8000);
 auto md=missing.Prepare(1,0x7000,540,0x1000,{1920,1080});
 missing.FinishSizing(md.ticket,md.change.to,100); // no setter observations
 missing.BeginHelper(1,0x1000,0x2000,md.change.to,100,false);
 assert(!R::Active(missing.Setter(1,0x1000,0x2000,true,960)));
 missing.End(1,m);
}
