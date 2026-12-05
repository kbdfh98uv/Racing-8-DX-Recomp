// SPDX-License-Identifier: GPL-3.0-or-later
#include "core/arm/recomp/host_hooks.h"
#include <cassert>
#include <iostream>
#include <vector>
#include <atomic>
#include <thread>
#include <sys/wait.h>
#include <unistd.h>
namespace Core { class System {}; namespace KartHookTrace { void NoteHookAddress(u64) {} } }
using namespace Core::RecompHooks;
int main(){
    Core::System system; u64 x[32]{}, pc=0x1000, v[32][2]{}, fpcr=0, fpsr=0; u8 flags[4]{};
    HookContext ctx{x,pc,system,v,flags,&fpcr,&fpsr};
    Clear(); assert(!Active() && !Dispatch(ctx));
    std::vector<int> seen;
    Install(pc,[&](HookContext& c){seen.push_back(1); c.x[0]=17; return false;});
    Install(pc,[&](HookContext& c){seen.push_back(2); c.v[0][1]=8; *c.fpcr=9; *c.fpsr=10; c.nzcv[0]=1; c.pc=c.x[30]; return true;});
    Install(pc,[&](HookContext&){seen.push_back(3); return false;});
    x[30]=0x2000; assert(MayHook(pc) && Dispatch(ctx));
    assert((seen==std::vector<int>{1,2}) && x[0]==17 && v[0][1]==8 && fpcr==9 && fpsr==10 && flags[0]==1 && pc==0x2000);
    Remove(0x1000); pc=0x1000; assert(!Dispatch(ctx) && !Active());
    unsigned returns=0; OnReturn(0x3000,0x8000,[&](HookContext& c){++returns; assert(c.x[0]==17);});
    pc=0x3000; x[31]=0x9000; assert(!Dispatch(ctx) && returns==0);
    x[31]=0x8000; assert(!Dispatch(ctx) && returns==1); assert(!Dispatch(ctx) && returns==1);
    x[30]=0x4000; TrapReturn(ctx,[&](HookContext&){++returns;}); auto trap=x[30];
    pc=trap; assert(Dispatch(ctx) && pc==0x4000 && returns==2); pc=trap; assert(!Dispatch(ctx));
    x[30]=0x5000; TrapReturn(ctx,[&](HookContext& c){c.pc=0x6000;}); pc=x[30]; assert(Dispatch(ctx)&&pc==0x6000);
    x[30]=0x7000; TrapReturn(ctx,[&](HookContext&){++returns;}); trap=x[30];
    OnReturn(0x9000,0x8000,[&](HookContext&){++returns;}); Clear();
    pc=trap; assert(!Active() && !Dispatch(ctx) && returns==2); pc=0x9000; assert(!Dispatch(ctx));
    // Concurrent readers use the actual lock-free slot code.
    std::atomic<unsigned> calls{0}; std::vector<std::thread> workers;
    Install(0x10000,[&](HookContext&){calls.fetch_add(1); return false;});
    for(int i=0;i<4;++i)workers.emplace_back([&]{u64 regs[32]{}, at=0x10000, vec[32][2]{}; HookContext c{regs,at,system,vec}; for(int j=0;j<5000;++j)Dispatch(c);});
    for(auto& t:workers){t.join();} assert(calls==20000); Clear();
    // Check saturation fail-closed in a child. A million simultaneous traps
    // must never overwrite a live continuation or return a duplicate LR.
    const auto child=fork(); assert(child>=0); if(child==0){for(unsigned i=0;i<=(1u<<20);++i){x[30]=0x8000;TrapReturn(ctx,{});} _Exit(0);}
    int status=0; assert(waitpid(child,&status,0)==child); assert(WIFSIGNALED(status)&&WTERMSIG(status)==SIGABRT);
    std::cout << "PASS hooks: ordering, register/SIMD/FP mutation, handled/observer, removal, SP match, one-shot, trap redirect, clear, 20000 concurrent dispatches, saturation\n";
}
