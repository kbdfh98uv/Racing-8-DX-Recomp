// SPDX-License-Identifier: GPL-3.0-or-later
#include "src/suyu_cmd/native_gpu/low_spec_readonly_upload.h"
#include <cassert>
#include <vector>
#include <random>
#include <iostream>
using namespace KartRecomp::LowSpec;
int main(){
 ReadOnlyUploads cache;
 std::mt19937 rng(821);
 size_t tested=0;
 for(unsigned t=0;t<100000;++t){
  const uint64_t key=rng(), n=1+rng()%4096, avail=rng()%(n+1), offset=(rng()%10000)*16;
  cache.Store(key,n,avail,offset);
  uint64_t len=1+rng()%8192, have=rng()%(len+1), align=1ull<<(rng()%10);
  if(t%2==0){len=1+rng()%n;have=std::min(avail,len);}
  const bool want=len<=n&&have==std::min(avail,len)&&offset%align==0;
  auto got=cache.Find(key,len,have,align); assert(bool(got)==want);if(got)assert(*got==offset);
  assert(!cache.Find(key^0x100, len,have,align));
  if(t%2)cache.Invalidate(key);else cache.Clear(); assert(!cache.Find(key,n,avail,16)); ++tested;
 }
 // The compact representation must never truncate a large request.
 static_assert(sizeof(ReadOnlyUploads)<=6144);
 constexpr uint64_t top=UINT32_MAX;
 cache.Store(0,top,top,top);assert(cache.Find(0,top,top,1)==top);
 cache.Store(0,top+1,top,0);assert(!cache.Find(0,1,1,1));
 cache.Store(0,16,16,top+1);assert(!cache.Find(0,1,1,1));
 cache.Store(0,16,17,0);assert(!cache.Find(0,1,1,1));
 cache.Store(0,16,16,0);assert(cache.Find(0,16,16,1)==0);
 LastIndexUpload index;
 for(unsigned width:{1,2,4})for(unsigned n:{1,7,32,4096,65536}){
  if(n*width>LastIndexUpload::Limit)continue;
  const size_t bytes=n*width;std::vector<uint8_t> data(bytes);for(auto &v:data)v=rng();
  index.Clear(); memcpy(index.Scratch(),data.data(),bytes);assert(!index.Find(7,bytes,width));
  index.Store(7,bytes,width,{256,42});
  for(unsigned t=0;t<100;++t){memcpy(index.Scratch(),data.data(),bytes);auto hit=index.Find(7,bytes,width);assert(hit&&hit->offset==256&&hit->highest==42);assert(!index.Find(8,bytes,width));assert(!index.Find(7,bytes,width^1));index.Scratch()[rng()%bytes]^=1;assert(!index.Find(7,bytes,width));++tested;}
  index.Clear();assert(!index.Find(7,bytes,width));
 }
 std::cout<<tested<<" equivalence/invalidation cases PASS\n";
}
