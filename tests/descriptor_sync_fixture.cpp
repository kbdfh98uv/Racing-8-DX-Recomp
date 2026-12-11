// SPDX-License-Identifier: GPL-3.0-or-later
#include "src/suyu_cmd/kr_platform.h"
#include <algorithm>
#include <array>
#include <cassert>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <random>
#include <string>
#include <vector>
using u32=uint32_t; using u64=uint64_t; using f32=float;
using VkPipeline=unsigned; using VkPipelineLayout=unsigned; using VkDescriptorSet=unsigned; using VkFence=unsigned; using VkImageView=unsigned; using VkFormat=unsigned; using VkDescriptorSetLayout=unsigned;
constexpr unsigned VK_NULL_HANDLE=0,VK_PIPELINE_BIND_POINT_GRAPHICS=1,VK_TRUE=1,VK_SUCCESS=0;
constexpr unsigned VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER=1,VK_DESCRIPTOR_TYPE_STORAGE_BUFFER=2,VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER=3,VK_STRUCTURE_TYPE_WRITE_DESCRIPTOR_SET=4,VK_STRUCTURE_TYPE_DESCRIPTOR_SET_ALLOCATE_INFO=5,VK_IMAGE_LAYOUT_GENERAL=6;
struct VkDescriptorBufferInfo {u64 buffer,offset,range;};
struct VkDescriptorImageInfo {u64 sampler,imageView;unsigned imageLayout;};
struct VkWriteDescriptorSet {unsigned sType=0;const void* pNext=nullptr;VkDescriptorSet dstSet=0;u32 dstBinding=0,dstArrayElement=0,descriptorCount=0,descriptorType=0;const VkDescriptorImageInfo* pImageInfo=nullptr;const VkDescriptorBufferInfo* pBufferInfo=nullptr;};
struct VkDescriptorSetAllocateInfo {unsigned sType;unsigned descriptorPool=0,descriptorSetCount=0;const VkDescriptorSetLayout* pSetLayouts=nullptr;};
struct Profile {enum {Wait};struct Scope {Scope(Profile&,int){}};};
namespace FSR { template<class... T> void FsrEasuConOffset(T...){ } template<class... T> void FsrRcasCon(T...){ } }
struct FsrPipes{unsigned easu=1,rcas=2;};
struct Image {unsigned image=1,width=8,height=8,sample_view=7;struct {unsigned format=1;} info;};
struct Harness {
 unsigned cmd=1,device=1; VkPipeline last_draw_pipeline=0;
 struct {unsigned valid=0;} draw_dynamic;
 VkPipelineLayout last_draw_descriptor_layout=0; VkDescriptorSet last_draw_descriptor_set=0;
 std::string last_push_descriptor_key,push_descriptor_scratch;u64 descriptor_cache_hits=0;
 bool prev_frame_done=false,fg_on=false,hdr_active=false; void* current_frame=this;
 unsigned next_flight=1,flight=1,descriptor_pool=10,fsr_dsl=11,fsr_sampler=12;static constexpr u32 kFlights=2;
 struct Flight{VkFence fence;}; Flight flights[2]={{21},{22}};VkFence fence2=23;Profile prof;
 struct Overlay{float sharp=1;float SharpnessStops(){return sharp;}} menu;Overlay* overlay=&menu;
 bool create_ok=true;unsigned draws=0;
 void DestroyImageNow(Image&){} bool CreateAuxImage(Image&,VkFormat,u32,u32,bool){return create_ok;}
 void FsrDraw(VkPipeline,VkDescriptorSet set,VkImageView,u32,u32,const u32*){assert(set);++draws;}
 struct Api {
  unsigned pushes=0,binds=0,waits=0,allocs=0,updates=0; bool fail_alloc=false;std::vector<unsigned> sets;
  void vkCmdBindPipeline(unsigned,unsigned,VkPipeline){}
  void vkCmdBindDescriptorSets(unsigned,unsigned,VkPipelineLayout,unsigned,unsigned,const VkDescriptorSet*,unsigned,const void*){++binds;}
  void vkCmdPushDescriptorSetKHR(unsigned,unsigned,VkPipelineLayout,unsigned,unsigned,const VkWriteDescriptorSet*){++pushes;}
  void vkWaitForFences(unsigned,u32 n,const VkFence* f,unsigned all,u64 timeout){assert(n==2&&f[0]==21&&f[1]==23&&all==VK_TRUE&&timeout==UINT64_MAX);++waits;}
  unsigned vkAllocateDescriptorSets(unsigned,const VkDescriptorSetAllocateInfo* a,VkDescriptorSet* s){assert(a->descriptorPool==10&&a->pSetLayouts[0]==11);++allocs;if(fail_alloc)return 9;for(u32 i=0;i<a->descriptorSetCount;++i)s[i]=100+i;return VK_SUCCESS;}
  void vkUpdateDescriptorSets(unsigned,unsigned n,const VkWriteDescriptorSet* w,unsigned,const void*){assert(n==1);sets.push_back(w->dstSet);++updates;}
  void vkDeviceWaitIdle(unsigned){}
 } vk;
/* EXACT_BINDERS */
/* EXACT_WAIT */
/* EXACT_FSR */
};
void TestKeyEncoding() {
 std::array<VkDescriptorBufferInfo,128> buffers;
 std::array<VkDescriptorImageInfo,128> images;
 std::mt19937_64 rand(413);
 for (auto& b : buffers) b={rand(),rand(),rand()};
 for (auto& im : images) im={rand(),rand(),static_cast<u32>(rand())};
 std::string key;
 auto check=[&](const std::vector<VkWriteDescriptorSet>& writes) {
  constexpr VkPipelineLayout layout=37;
  std::string expected;
  const auto put=[&](const auto& value) {
   expected.append(reinterpret_cast<const char*>(&value),sizeof(value));
  };
  put(layout);
  put(static_cast<u32>(writes.size()));
  for (const auto& w : writes) {
   put(w.dstBinding);put(w.dstArrayElement);put(w.descriptorType);put(w.descriptorCount);
   for (u32 k=0;k<w.descriptorCount;++k) {
    if (w.descriptorType==VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER) {
     const auto& im=w.pImageInfo[k];
     put(im.sampler);put(im.imageView);put(im.imageLayout);
    } else {
     const auto& b=w.pBufferInfo[k];
     put(b.buffer);put(b.offset);put(b.range);
    }
   }
  }
  assert(Harness::BuildPushDescriptorKey(key,layout,writes));
  assert(key==expected);
 };
 for (u32 n : {1u,2u,4u,8u,16u,32u,64u,128u}) {
  for (u32 type : {VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER,VK_DESCRIPTOR_TYPE_STORAGE_BUFFER,
                   VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER}) {
   std::vector<VkWriteDescriptorSet> writes(n);
   for (u32 i=0;i<n;++i) {
    auto& w=writes[i];
    w.dstBinding=static_cast<u32>(rand());
    w.dstArrayElement=static_cast<u32>(rand());
    w.descriptorType=i%2 ? type : VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;
    w.descriptorCount=128/n;
    w.pBufferInfo=buffers.data()+i*(128/n);
    w.pImageInfo=images.data()+i*(128/n);
   }
   check(writes);
   writes.back().descriptorCount=1;
   check(writes);
   writes.back().descriptorCount=129;
   assert(!Harness::BuildPushDescriptorKey(key,37,writes));
   writes.back().descriptorCount=0;
   assert(!Harness::BuildPushDescriptorKey(key,37,writes));
   writes.back().descriptorCount=1;
   writes.back().descriptorType=0;
   assert(!Harness::BuildPushDescriptorKey(key,37,writes));
   writes.back().descriptorType=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;
   writes.back().pImageInfo=nullptr;
   assert(!Harness::BuildPushDescriptorKey(key,37,writes));
  }
 }
 assert(!Harness::BuildPushDescriptorKey(key,0,{}));
 assert(!Harness::BuildPushDescriptorKey(key,37,std::vector<VkWriteDescriptorSet>(129)));
}
int main(){
 TestKeyEncoding();
 Harness h;
 const char* push_reuse=std::getenv("KARTRECOMP_NATIVE_PUSH_REUSE");
 const bool reuse=(push_reuse?std::string_view{push_reuse}=="1":KrPlatform::LowSpecEnabled())&&!std::getenv("KARTRECOMP_NATIVE_NO_BIND_REUSE");
 VkDescriptorBufferInfo buf{3,4,64};VkDescriptorImageInfo im{8,9,1};
 std::vector<VkWriteDescriptorSet> w(2);w[0].descriptorCount=1;w[0].descriptorType=VK_DESCRIPTOR_TYPE_UNIFORM_BUFFER;w[0].pBufferInfo=&buf;w[1].dstBinding=1;w[1].descriptorCount=1;w[1].descriptorType=VK_DESCRIPTOR_TYPE_COMBINED_IMAGE_SAMPLER;w[1].pImageInfo=&im;
 for(int i=0;i<1000;++i){h.BindDrawPipeline(10);h.PushDrawDescriptors(20,w);} assert(h.vk.pushes==(reuse?1u:1000u));
 auto n=h.vk.pushes;buf.offset++;h.PushDrawDescriptors(20,w);im.imageLayout++;h.PushDrawDescriptors(20,w);w[1].dstArrayElement++;h.PushDrawDescriptors(20,w);h.PushDrawDescriptors(21,w);h.BindDrawDescriptorSet(21,31);h.PushDrawDescriptors(21,w);h.InvalidateDrawDescriptorSet();h.PushDrawDescriptors(21,w);h.last_draw_pipeline=0;h.BindDrawPipeline(10);h.PushDrawDescriptors(21,w);assert(h.vk.pushes==n+7);
 w[0].pNext=&buf;n=h.vk.pushes;h.PushDrawDescriptors(21,w);h.PushDrawDescriptors(21,w);assert(h.vk.pushes==n+2);w[0].pNext=nullptr;
 h.WaitPrevFrame();h.WaitPrevFrame();assert(h.vk.waits==1);
 const char* flag=std::getenv("KARTRECOMP_NATIVE_FSR_FLIGHT_SETS");
 const char* low=std::getenv("KARTRECOMP_LOW_SPEC");
 const bool low_spec=low&&std::string_view{low}=="1";
 const bool flight_sets=flag?std::string_view{flag}=="1":low_spec;
 assert(KrPlatform::LowSpecEnabled()==low_spec);
 for(int sharp:{0,1})for(bool fg:{false,true})for(bool hdr:{false,true})for(bool fail:{false,true}){
  Harness b;b.fg_on=fg;b.hdr_active=hdr;b.vk.fail_alloc=fail;b.menu.sharp=sharp?1:-1;Image mid;FsrPipes p;b.FsrRun(p,5,8,8,6,8,8,1,mid,30,31);
  const bool eligible=flight_sets&&!fg&&!hdr;const bool fresh=eligible&&!fail;
  const bool rcas=sharp&&!low_spec;
  assert(b.vk.allocs==unsigned(eligible));assert(b.vk.waits==unsigned(!fresh));assert(b.vk.updates==unsigned(rcas?2:1));assert(b.draws==b.vk.updates);assert(b.vk.sets[0]==(fresh?100u:30u));if(rcas)assert(b.vk.sets[1]==(fresh?101u:31u));
 }
}
