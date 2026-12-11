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
 // Byte 255 is preserved; this path did not treat it as restart.
 for (unsigned n=0;n<=1024;++n) {
  for (unsigned offset : {0u, 1u, 4u, 15u}) {
   std::vector<uint8_t> src(n+offset,0xA5), dst(2*n+offset,0x5A);
   auto* in=src.data()+offset; auto* out=dst.data()+offset;
   uint32_t expected=0;
   for (unsigned i=0;i<n;++i) {
    in[i]=rng()%(1+n%256);
    expected=std::max<uint32_t>(expected,in[i]);
   }
   assert(WidenIndices8(in,out,n)==expected);
   for (unsigned i=0;i<n;++i) {
    uint16_t got;
    std::memcpy(&got,out+i*sizeof(got),sizeof(got));
    assert(got==in[i]);
   }
   for (unsigned i=0;i<offset;++i) assert(dst[i]==0x5A && src[i]==0xA5);
   ++tested;
  }
 }
 std::vector<uint8_t> big(65536,11), out(2*big.size());
 big.back()=255;
 assert(WidenIndices8(big.data(),out.data(),big.size())==255);
 uint16_t last;
 std::memcpy(&last,out.data()+out.size()-sizeof(last),sizeof(last));
 assert(last==255);
 // Check exact uploaded data, unaligned endpoints and unsigned bounds.
 // All-restart lists must return zero while still copying every restart word.
 for (unsigned n=0;n<=512;++n) {
  for (unsigned offset : {0u, 1u, 4u, 15u}) {
   std::vector<uint8_t> src(std::max(4*n+offset,1u),0xA5), dst(src.size(),0x5A);
   auto* in=src.data()+offset; auto* output=dst.data()+offset;
   uint32_t expected=0;
   for (unsigned i=0;i<n;++i) {
    const uint32_t word=(i%5==0 || n%5==0) ? UINT32_MAX :
                        (n%2 ? static_cast<uint32_t>(rng()) | 0x80000000u : rng() & 0xFFFF);
    std::memcpy(in+4*i,&word,sizeof(word));
    if(word!=UINT32_MAX)expected=std::max(expected,word);
   }
   assert(CopyIndices32(in,output,n)==expected);
   assert(std::memcmp(in,output,4*n)==0);
   for (unsigned i=0;i<offset;++i) assert(dst[i]==0x5A);
   ++tested;
  }
 }
 // Overwriting a full seed must equal the original seed/resize/copy path.
 // Partial writes preserve both the old bytes and zero-filled gaps.
 size_t uniform_cases=0;
 for (size_t seed_size : {0u,1u,16u,64u,256u,4096u}) {
  std::vector<uint8_t> seed(seed_size);
  for (auto& byte : seed) byte=rng();
  for (size_t existing : {0u,1u,17u,512u,4096u})
   for (size_t offset : {0u,1u,16u,63u,256u,8192u})
    for (size_t count : {0u,1u,16u,64u,256u,4096u,8192u}) {
     std::vector<uint8_t> bytes(count), actual(existing);
     for (auto& byte : bytes) byte=rng();
     for (auto& byte : actual) byte=rng();
     auto expected=actual;
     for (size_t repeat=0;repeat<2;++repeat) {
      if (expected.empty() && seed_size) expected=seed;
      if (expected.size()<offset+count) expected.resize(offset+count);
      if (count) std::memcpy(expected.data()+offset,bytes.data(),count);
      const auto* initial=actual.empty() && seed_size ? seed.data() : nullptr;
      UpdateUniformShadow(actual,initial,initial ? seed_size : 0,offset,bytes.data(),count);
      assert(actual==expected);
      for (auto& byte : bytes) byte=rng();
      ++uniform_cases;
     }
    }
 }
 std::cout<<uniform_cases<<" uniform seed/overwrite cases PASS\n";
 std::cout<<tested<<" equivalence/invalidation cases PASS\n";
}
