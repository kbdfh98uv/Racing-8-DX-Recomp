#include "core/arm/recomp/graphics/RenderTargetBudget.h"
#include <cassert>
#include <array>
namespace R=Core::NativeGameFns::RenderTargetBudget;
int main(){
 for(auto site:std::array<unsigned,5>{0x713738,0x714afc,0xad47c4,0xac162c,0xac184c}){
  auto c=R::Plan(720,site,{1920,1080}); assert((c.to==R::Extent{1280,720}));
  assert(R::SetterMatches(c,true,1280)&&R::SetterMatches(c,false,720));
  assert(!R::SetterMatches(c,true,128)&&!R::SetterMatches(c,false,128));
  assert(!R::Active(R::Plan(720,site,{128,128})));
  auto w=0x94000000u | (static_cast<unsigned>((0x680c04-static_cast<int>(site))/4)&0x3ffffffu);
  assert(R::CallsHelper(site,w)&&!R::CallsHelper(site,w+1));
 }
 assert(!R::Active(R::Plan(720,0x663ae0,{1920,1080})));
 assert(!R::Active(R::Plan(720,0x624db4,{1920,1080})));
 assert((R::Plan(540,0x714afc,{960,540}).to==R::Extent{480,270}));
 assert(R::LoadBase(0x79400001u|(4u<<10)|(19u<<5),8)==19);
 assert(R::LoadBase(0x79400001u|(5u<<10)|(19u<<5),10)==19);
 assert(R::LoadBase(0x79400001u|(4u<<10)|(1u<<5),8)==-1);
 assert(R::MoveArg(0xaa0003e0u|(2u<<16)|19u,19)==2);
 auto c=R::Plan(720,0x713738,{1920,1080}); R::Binding b; b.Add(c);b.Add(c);assert(b.Get()==c);
 int r[4]{0,0,1920,1080};assert(R::Rect(b.Get(),r)&&r[2]==1280&&r[3]==720); assert(!R::Rect(b.Get(),r));
 int p[4]{300,150,900,450}; assert(!R::Rect(c,p)); assert(R::Rect(c,p,true)&&p[0]==200&&p[1]==100&&p[2]==600&&p[3]==300);
 b.Add({});assert(!R::Active(b.Get()));int n[4]{0,0,512,512};assert(!R::Rect(b.Get(),n));
 R::Binding mixed;mixed.Add(c);mixed.Add(R::Plan(540,0xad47c4,{1920,1080}));assert(!R::Active(mixed.Get()));
}
