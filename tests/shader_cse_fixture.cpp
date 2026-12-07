// SPDX-License-Identifier: GPL-3.0-or-later
#include "core/nvn_host/low_spec_shader_cse.h"
#include <cassert>
#include <iostream>
#include <random>
#include <vector>
#include <list>
#include <array>
enum class Op { IAdd32,ISub32,IMul32,BitwiseAnd32,BitwiseOr32,BitwiseXor32,BitwiseNot32,BitCount32,IEqual,INotEqual,LogicalAnd,LogicalOr,LogicalXor,LogicalNot,FloatAdd,Load,Store,Identity,Nop,Phi,GetCbufU32,GetCbufF32,ImageSampleExplicitLod,ImageFetch,ImageSampleImplicitLod,Barrier };
struct Inst;
enum class Ty { Void, U1, U32, F32, Opaque };
struct Value {
    uint32_t n=0; Inst* ptr=nullptr; Ty ty=Ty::Void;
    Value()=default; explicit Value(uint32_t x):n(x),ty(Ty::U32){}
    explicit Value(Inst* p):ptr(p),ty(Ty::Opaque){}
    static Value FloatBits(uint32_t bits){Value v{bits};v.ty=Ty::F32;return v;}
    bool operator==(const Value&)const=default;
    Inst* TryInstRecursive()const;
    bool IsEmpty()const{return ty==Ty::Void;}
    Ty Type()const{return ty;}
    bool U1()const{return n!=0;}
    uint32_t U32()const{return n;}
    float F32()const{return std::bit_cast<float>(n);}
};
struct Inst {Op op;std::array<Value,5> a{};uint32_t flags=0;bool used=true,pseudo=false;Op GetOpcode()const{return op;}bool HasUses()const{return used;}bool HasAssociatedPseudoOperation()const{return pseudo;}bool MayHaveSideEffects()const{return op==Op::Store;}template<class T>T Flags()const{return static_cast<T>(flags);}size_t NumArgs()const{if(op==Op::ImageSampleExplicitLod||op==Op::ImageFetch||op==Op::ImageSampleImplicitLod)return 5;return op==Op::BitwiseNot32||op==Op::BitCount32||op==Op::LogicalNot||op==Op::Identity?1:2;} Value Arg(size_t i)const{return a[i];}void ReplaceUsesWith(Value v){op=Op::Identity;a={v,Value{}};}};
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
int main(){TestLifetimeGuard();TestReadCse();using KartRecomp::LowSpec::EliminateLocalIntegerDuplicates;std::mt19937 rng(46);unsigned cases=0;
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
