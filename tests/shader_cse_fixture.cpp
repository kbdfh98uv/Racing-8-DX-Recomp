// SPDX-License-Identifier: GPL-3.0-or-later
#include "core/nvn_host/low_spec_shader_cse.h"
#include <cassert>
#include <iostream>
#include <random>
#include <vector>
#include <list>
#include <array>
enum class Op { IAdd32,ISub32,IMul32,BitwiseAnd32,BitwiseOr32,BitwiseXor32,BitwiseNot32,BitCount32,IEqual,INotEqual,LogicalAnd,LogicalOr,LogicalXor,LogicalNot,FloatAdd,Load,Store,Identity,Nop,Phi,GetCbufU32,GetCbufF32,ImageSampleExplicitLod,ImageFetch,ImageSampleImplicitLod,Barrier,CompositeConstructU32x2,CompositeExtractU32x2,CompositeConstructF32x4,CompositeExtractF32x4,ConvertU32F32,ShiftLeftLogical32,SelectU32,SelectF32,FAdd32,FMul32,GetAttribute,GetAttributeU32,Derivative };
struct Inst;
enum class Ty { Void, U1, U32, F32, Opaque };
struct Value {
    uint32_t n=0; Inst* ptr=nullptr; Ty ty=Ty::Void;
    Value()=default; explicit Value(uint32_t x):n(x),ty(Ty::U32){}
    explicit Value(Inst* p):ptr(p),ty(Ty::Opaque){}
    static Value Bool(bool x){Value v{uint32_t(x)};v.ty=Ty::U1;return v;}
    static Value FloatBits(uint32_t bits){Value v{bits};v.ty=Ty::F32;return v;}
    bool operator==(const Value&)const=default;
    Inst* TryInstRecursive()const;
    bool IsEmpty()const{return ty==Ty::Void;}
    Ty Type()const{return ty;}
    bool U1()const{return n!=0;}
    uint32_t U32()const{return n;}
    float F32()const{return std::bit_cast<float>(n);}
};
struct Inst {Op op;std::array<Value,5> a{};uint32_t flags=0;bool used=true,pseudo=false;Op GetOpcode()const{return op;}bool HasUses()const{return used;}bool HasAssociatedPseudoOperation()const{return pseudo;}bool MayHaveSideEffects()const{return op==Op::Store;}template<class T>T Flags()const{return static_cast<T>(flags);}size_t NumArgs()const{if(op==Op::CompositeConstructF32x4)return 4;if(op==Op::ConvertU32F32)return 1;if(op==Op::SelectU32||op==Op::SelectF32)return 3;if(op==Op::ImageSampleExplicitLod||op==Op::ImageFetch||op==Op::ImageSampleImplicitLod)return 5;return op==Op::BitwiseNot32||op==Op::BitCount32||op==Op::LogicalNot||op==Op::Identity?1:2;} Value Arg(size_t i)const{return a[i];}void ReplaceUsesWith(Value v){op=Op::Identity;a={v,Value{}};}};
Inst* Value::TryInstRecursive()const{return ptr&&ptr->op==Op::Identity?ptr->a[0].TryInstRecursive():ptr;}
struct Block{std::list<Inst> inst;auto begin(){return inst.begin();}auto& Instructions(){return inst;}};
struct Program{std::vector<Block*> blocks;};
void TestReadCse() {
    using KartRecomp::LowSpec::EliminateLocalReadDuplicates;
    std::mt19937 rng(4700);
    constexpr std::array ops{Op::GetCbufU32,Op::GetCbufF32,Op::ImageSampleExplicitLod,
                             Op::ImageFetch,Op::ImageSampleImplicitLod};
    for(unsigned t=0;t<100000;++t){
        Block b;
        const auto op=ops[rng()%ops.size()];
        const bool texture=op==Op::ImageSampleExplicitLod||op==Op::ImageFetch;
        Inst a{op,{Value{uint32_t(rng())},Value{uint32_t(rng())}}};
        if(texture)a.a[4]=Value::FloatBits(0x80000000u);
        Inst c=a;
        const unsigned gap=rng()%6, mode=rng()%10;
        if(mode==1)c.flags=1;
        if(mode==2)c.pseudo=true;
        if(mode==3)a.pseudo=true;
        if(mode==4)c.a[1].n^=1;
        if(mode==5)c.used=false;
        if(mode==8&&texture)c.a[4]=Value::FloatBits(0);
        if(mode==9)a.used=false;
        b.inst.push_back(a);
        for(unsigned i=0;i<gap;++i)
            b.inst.push_back({i==0&&mode==6?Op::Store:i==0&&mode==7?Op::Barrier:Op::IAdd32});
        b.inst.push_back(c);
        Program p{{&b}};
        const bool want=op!=Op::ImageSampleImplicitLod&&gap<4&&mode!=1&&mode!=2&&mode!=3&&
            mode!=4&&mode!=5&&mode!=9&&!(gap&&(mode==6||mode==7))&&!(texture&&mode==8);
        const auto counts=EliminateLocalReadDuplicates<Op,Program,Value>(p);
        assert(counts.uniforms==unsigned(want&&!texture));
        assert(counts.textures==unsigned(want&&texture));
        assert((b.inst.back().op==Op::Identity)==want);
        if(want)assert(b.inst.back().a[0].ptr==&b.inst.front());
    }
    Block a,b;
    a.inst.push_back({Op::GetCbufU32});b.inst.push_back({Op::GetCbufU32});
    Program p{{&a,&b}};
    auto counts=EliminateLocalReadDuplicates<Op,Program,Value>(p);
    assert(!counts.uniforms&&!counts.textures);
    Block tex;
    Inst x{Op::ImageFetch,{Value{3u},Value{8u},Value::FloatBits(0x7fc00001u)}};
    Inst y=x;y.a[2]=Value::FloatBits(0x7fc00002u);
    tex.inst.push_back(x);tex.inst.push_back(y);
    Program q{{&tex}};
    counts=EliminateLocalReadDuplicates<Op,Program,Value>(q);
    assert(!counts.textures);
    std::cout<<"100000 bounded read CSE cases PASS\\n";
}
void TestLifetimeGuard() {
    using namespace KartRecomp::LowSpec;
    for (Op op : {Op::IAdd32, Op::GetCbufU32, Op::ImageFetch}) {
        for (bool overlap : {false,true}) {
            Block b;
            Inst base{op,{Value{1u},Value{2u}}};
            b.inst.push_back(base);
            auto* prior=&b.inst.back();
            b.inst.push_back({Op::IAdd32,{Value{prior},Value{3u}}});
            b.inst.push_back(base);
            auto* candidate=&b.inst.back();
            b.inst.push_back({Op::Store,{Value{candidate},Value{4u}}});
            if(overlap)b.inst.push_back({Op::Store,{Value{prior},Value{5u}}});
            Program p{{&b}};
            const auto before=LocalSsaPeak<Op>(p);
            std::size_t removed=0;
            if(op==Op::IAdd32)removed=EliminateLocalIntegerDuplicates<Op,Program,Value>(p,true);
            else {auto n=EliminateLocalReadDuplicates<Op,Program,Value>(p,true);removed=n.uniforms+n.textures;}
            assert(removed==unsigned(overlap));
            assert((candidate->op==Op::Identity)==overlap);
            assert(LocalSsaPeak<Op>(p)<=before);
        }
    }
    std::cout<<"6 lifetime guard scenarios PASS\\n";
}
void TestShapes() {
    using KartRecomp::LowSpec::SimplifyLocalShapes;
    std::mt19937 rng(4831);
    for (unsigned t=0;t<50000;++t) {
        Block b;
        const bool fp=(rng()&1)!=0;
        const unsigned n=fp?4:2;
        Inst vector{fp?Op::CompositeConstructF32x4:Op::CompositeConstructU32x2};
        for(unsigned i=0;i<n;++i)
            vector.a[i]=fp?Value::FloatBits(rng()):Value{uint32_t(rng())};
        b.inst.push_back(vector);
        auto* source=&b.inst.back();
        unsigned index=rng()%(n+1),mode=rng()%5;
        Inst extract{fp?Op::CompositeExtractF32x4:Op::CompositeExtractU32x2,
                     {Value{source},Value{uint32_t(index)}}};
        if(mode==1)extract.flags=1;
        if(mode==2)extract.pseudo=true;
        if(mode==3)source->flags=1;
        if(mode==4)b.inst.push_back({Op::Store});
        b.inst.push_back(extract);
        Program p{{&b}};
        const auto counts=SimplifyLocalShapes<Op,Program,Value>(p);
        const bool want=index<n&&mode==0;
        assert(counts.extract==unsigned(want));
        if(want){
            assert(b.inst.back().op==Op::Identity);
            assert(b.inst.back().a[0]==vector.a[index]);
        }
    }
    for(bool reorder:{false,true}){
        Block b;
        b.inst.push_back({Op::Load});
        auto* source=&b.inst.back();
        b.inst.push_back({Op::CompositeExtractU32x2,{Value{source},Value{uint32_t(reorder?1:0)}}});
        auto* x=&b.inst.back();
        b.inst.push_back({Op::CompositeExtractU32x2,{Value{source},Value{uint32_t(reorder?0:1)}}});
        auto* y=&b.inst.back();
        b.inst.push_back({Op::CompositeConstructU32x2,{Value{x},Value{y}}});
        auto* dest=&b.inst.back();
        b.inst.push_back({Op::Store,{Value{dest},Value{source}}});
        Program p{{&b}};
        const auto counts=SimplifyLocalShapes<Op,Program,Value>(p);
        assert(counts.construct==unsigned(!reorder));
        if(!reorder)assert(dest->a[0].ptr==source);
    }
    for(Op op:{Op::ConvertU32F32,Op::ShiftLeftLogical32}) {
        for(bool mismatch:{false,true}){
            Block b;
            Inst a{op,{Value{5u},Value{2u}}},c=a;
            if(mismatch)c.flags=1;
            b.inst.push_back(a);auto* first=&b.inst.back();
            b.inst.push_back(c);auto* last=&b.inst.back();
            b.inst.push_back({Op::Store,{Value{first},Value{last}}});
            Program p{{&b}};
            const auto counts=SimplifyLocalShapes<Op,Program,Value>(p);
            assert(counts.conversion+counts.address==unsigned(!mismatch));
            if(!mismatch)assert(last->a[0].ptr==first);
        }
    }
    for(bool cond:{false,true}){
        Block b;
        b.inst.push_back({Op::SelectU32,{Value::Bool(cond),Value{7u},Value{9u}}});
        Program p{{&b}};
        const auto counts=SimplifyLocalShapes<Op,Program,Value>(p);
        assert(counts.select==1);
        assert(b.inst.back().a[0].n==(cond?7u:9u));
    }
    std::cout<<"50000 randomized structural cases and directed scenarios PASS\\n";
}
void TestSpirvFlow() {
    using KartRecomp::LowSpec::CountSpirvFlow;
    const std::vector<uint32_t> header{0x07230203u,0x00010300u,0,100,0};
    auto words=header;
    auto append=[&](unsigned op,unsigned n){
        words.push_back((n<<16)|op);
        for(unsigned i=1;i<n;++i)words.push_back(1);
    };
    append(246,4);append(247,3);append(250,4);append(250,6);append(251,3);append(0,1);
    auto counts=CountSpirvFlow(words);
    assert(counts.valid&&counts.loops==1&&counts.selections==1&&counts.conditional==2&&counts.switches==1);
    words.push_back(0);
    assert(!CountSpirvFlow(words).valid);
    words=header;words.push_back((4u<<16)|250u);
    assert(!CountSpirvFlow(words).valid);
    words=header;append(247,4);
    assert(!CountSpirvFlow(words).valid);
    words=header;words[0]=0;
    assert(!CountSpirvFlow(words).valid);
}
void TestFragmentCse() {
    using KartRecomp::LowSpec::EliminateFragmentDuplicates;
    std::mt19937 rng(4917);
    for(unsigned t=0;t<50000;++t) {
        Block b;
        const bool attr=(rng()&1)!=0;
        const Op op=attr?Op::GetAttribute:Op::FMul32;
        Inst a{op,{attr?Value{uint32_t(rng())}:Value::FloatBits(rng()),Value::FloatBits(0x80000000u)}};
        Inst c=a;
        const unsigned mode=rng()%8;
        if(mode==1)c.flags=1;
        if(mode==2)c.a[1]=Value::FloatBits(0);
        if(mode==3)c.pseudo=true;
        if(mode==4)a.used=false;
        b.inst.push_back(a);
        auto* first=&b.inst.back();
        if(mode==5)b.inst.push_back({Op::Derivative});
        if(mode==6)b.inst.push_back({Op::Store});
        b.inst.push_back(c);
        auto* last=&b.inst.back();
        b.inst.push_back({Op::Store,{Value{last},mode==7?Value{7u}:Value{first}}});
        Program p{{&b}};
        auto counts=EliminateFragmentDuplicates<Op,Program,Value>(p);
        const bool want=mode==0;
        assert(counts.math==unsigned(want&&!attr));
        assert(counts.input==unsigned(want&&attr));
        if(want)assert(last->a[0].ptr==first);
    }
    std::cout<<"50000 exact fragment CSE scenarios PASS\\n";
}
int main(){TestFragmentCse();TestSpirvFlow();TestShapes();TestLifetimeGuard();TestReadCse();using KartRecomp::LowSpec::EliminateLocalIntegerDuplicates;std::mt19937 rng(46);unsigned cases=0;
 for(unsigned t=0;t<100000;++t){Block b;Op op=static_cast<Op>(rng()%16);Inst a{op,{Value{uint32_t(rng())},Value{uint32_t(rng())}}};Inst c=a;unsigned gap=rng()%10;unsigned mode=rng()%7;
 if(mode==1)c.flags=1;
 if(mode==2)c.pseudo=true;
 if(mode==3)a.pseudo=true;
 if(mode==4)c.a[0].n^=1;
 if(mode==5)c.used=false;
 b.inst.push_back(a);for(unsigned i=0;i<gap;++i)b.inst.push_back({mode==6&&i==0?Op::Store:Op::Nop});b.inst.push_back(c);Program p{{&b}};
 bool want=static_cast<unsigned>(op)<14&&gap<8&&mode!=1&&mode!=2&&mode!=3&&mode!=4&&mode!=5&&!(mode==6&&gap);
 auto n=EliminateLocalIntegerDuplicates<Op,Program,Value>(p);assert(n==unsigned(want));assert((b.inst.back().op==Op::Identity)==want);if(want)assert(b.inst.back().a[0].ptr==&b.inst.front());++cases;}
 Block a,b;a.inst.push_back({Op::IAdd32});b.inst.push_back({Op::IAdd32});Program p{{&a,&b}};assert((EliminateLocalIntegerDuplicates<Op,Program,Value>(p)==0));
 Block live;live.inst.push_back({Op::IAdd32});auto* x=&live.inst.back();live.inst.push_back({Op::IAdd32});auto* y=&live.inst.back();live.inst.push_back({Op::Store,{Value{x},Value{y}}});Program q{{&live}};
 assert((KartRecomp::LowSpec::LocalSsaPeak<Op>(q)==2));assert((EliminateLocalIntegerDuplicates<Op,Program,Value>(q)==1));assert((KartRecomp::LowSpec::LocalSsaPeak<Op>(q)==1));
 std::cout<<cases<<" bounded CSE cases PASS\n";
}
