// SPDX-License-Identifier: GPL-3.0-or-later
#include "core/nvn_host/low_spec_shader_cse.h"
#include <cassert>
#include <iostream>
#include <random>
#include <vector>
#include <list>
#include <array>
enum class Op { IAdd32,ISub32,IMul32,BitwiseAnd32,BitwiseOr32,BitwiseXor32,BitwiseNot32,BitCount32,IEqual,INotEqual,LogicalAnd,LogicalOr,LogicalXor,LogicalNot,FloatAdd,Load,Store,Identity,Nop,Phi };
struct Inst;
struct Value { uint32_t n=0; Inst* ptr=nullptr; Value()=default; explicit Value(uint32_t x):n(x){} explicit Value(Inst* p):ptr(p){} bool operator==(const Value&)const=default; Inst* TryInstRecursive()const; };
struct Inst {Op op;std::array<Value,2> a{};uint32_t flags=0;bool used=true,pseudo=false;Op GetOpcode()const{return op;}bool HasUses()const{return used;}bool HasAssociatedPseudoOperation()const{return pseudo;}bool MayHaveSideEffects()const{return op==Op::Store;}template<class T>T Flags()const{return static_cast<T>(flags);}size_t NumArgs()const{return op==Op::BitwiseNot32||op==Op::BitCount32||op==Op::LogicalNot||op==Op::Identity?1:2;} Value Arg(size_t i)const{return a[i];}void ReplaceUsesWith(Value v){op=Op::Identity;a={v,Value{}};}};
Inst* Value::TryInstRecursive()const{return ptr&&ptr->op==Op::Identity?ptr->a[0].TryInstRecursive():ptr;}
struct Block{std::list<Inst> inst;auto begin(){return inst.begin();}auto& Instructions(){return inst;}};
struct Program{std::vector<Block*> blocks;};
int main(){using KartRecomp::LowSpec::EliminateLocalIntegerDuplicates;std::mt19937 rng(46);unsigned cases=0;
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
