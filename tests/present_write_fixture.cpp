// SPDX-License-Identifier: GPL-3.0-or-later
#include <cassert>
#include <cstdint>
#include <iostream>
using u32=uint32_t;
struct Harness {
/* EXACT_GUARD */
public:
 static bool Test(bool enabled,bool hdr,bool fg,bool fsr,bool src,int dx,int dy,int dw,int dh,u32 w,u32 h) {return FullPresentWrite(enabled,hdr,fg,fsr,src,dx,dy,dw,dh,w,h);}
};
int main(){unsigned cases=0;
 for(bool enabled:{false,true})for(bool hdr:{false,true})for(bool fg:{false,true})for(bool fsr:{false,true})for(bool src:{false,true})
 for(int dx:{-1,0,1})for(int dy:{-1,0,1})for(int dw:{-1,0,639,640,641})for(int dh:{-1,0,359,360,361}){
 bool want=enabled&&!hdr&&!fg&&!fsr&&src&&dx==0&&dy==0&&dw==640&&dh==360;
 assert(Harness::Test(enabled,hdr,fg,fsr,src,dx,dy,dw,dh,640,360)==want);++cases;}
 assert(!Harness::Test(true,false,false,false,true,0,0,0,0,0,0));
 std::cout<<cases<<" presentation guard cases PASS\n";
}
