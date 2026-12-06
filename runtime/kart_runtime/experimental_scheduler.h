// SPDX-License-Identifier: GPL-3.0-or-later
// Bounded experimental single-core guest scheduler. No host thread per guest,
// and no fabricated success for services that have not been implemented.
#pragma once
#include "guest_context_abi.h"
#include <array>
#include <cstdint>
#include <limits>
namespace KartRuntime {
class ExperimentalScheduler {
public:
    static constexpr unsigned MaxThreads=16;
    static constexpr uint64_t TlsSize=0x200;
    static constexpr uint64_t CurrentThread=0xffff8000u;
    enum class State {Empty,Created,Runnable,Sleeping,Exited};
    enum class Service {Resume,Reschedule,ExitProcess,Unsupported,Rejected};
    struct Thread {
        GuestContextView context{};
        State state=State::Empty;
        uint64_t id=0,wake=0;
        bool handle=false;
    };
    std::array<Thread,MaxThreads> threads{};
    uint64_t next_id=1;
    // Experimental handles are monotonically allocated; never reuse a stale ID.
    bool Initialize(const GuestContextView& entry,uint64_t tls) {
        if(next_id!=1||entry.host_mem)return false;
        threads[0]={entry,State::Runnable,next_id++,0,true};
        threads[0].context.tpidrro_el0=tls;
        return true;
    }
    Thread* Find(uint64_t handle,unsigned current) {
        if(handle==CurrentThread)return &threads[current];
        for(auto& t:threads)if(t.handle&&t.id==handle)return &t;
        return nullptr;
    }
    template<class ValidEntry,class ValidStack,class InitTls>
    Service Dispatch(unsigned i,uint64_t now,ValidEntry valid_entry,ValidStack valid_stack,InitTls init_tls) {
        auto& t=threads[i];auto& c=t.context;
        const auto svc=c.pending_svc;
        switch(svc) {
        case 0x7: // ExitProcess
            for(auto& q:threads)if(q.state!=State::Empty)q.state=State::Exited;
            return Service::ExitProcess;
        case 0x8: { // CreateThread: x1 entry, x2 arg, x3 stack, x4 prio, x5 core
            if(!valid_entry(c.x[1])||!valid_stack(c.x[3])||
               c.x[4]>63||(c.x[5]>3&&c.x[5]!=0xfffffffeu&&c.x[5]!=UINT64_C(0xfffffffffffffffe)))
                return Service::Rejected;
            Thread* q=nullptr;
            for(auto& candidate:threads)
                if(candidate.state==State::Empty||(candidate.state==State::Exited&&!candidate.handle)){q=&candidate;break;}
            if(!q||next_id>=CurrentThread)return Service::Rejected;
            const uint64_t tls=init_tls(static_cast<unsigned>(q-threads.data()));
            *q={};q->context.tpidrro_el0=tls;q->state=State::Created;q->id=next_id++;q->handle=true;
            q->context.pc=c.x[1];q->context.x[0]=c.x[2];q->context.x[31]=c.x[3];
            q->context.x[30]=0; // a real thread must call ExitThread; no fake return trampoline
            q->context.pending_svc=UINT64_MAX;
            c.x[0]=0;c.x[1]=q->id;break;
        }
        case 0x9: { // StartThread
            auto* q=Find(c.x[0],i);
            if(!q||q->state!=State::Created)return Service::Rejected;
            q->state=State::Runnable;c.x[0]=0;break;
        }
        case 0xa: // ExitThread
            t.state=State::Exited;c.pending_svc=UINT64_MAX;return Service::Reschedule;
        case 0xb: { // SleepThread: signed ns; zero/-1/-2 are yield variants.
            const uint64_t ns=c.x[0];
            if(ns&&ns<=INT64_MAX){
                t.wake=ns>UINT64_MAX-now?UINT64_MAX:now+ns;t.state=State::Sleeping;
            } else if(ns!=0&&ns!=UINT64_MAX&&ns!=UINT64_MAX-1)return Service::Rejected;
            c.pending_svc=UINT64_MAX;return Service::Reschedule;
        }
        case 0x16: { // CloseHandle
            auto* q=Find(c.x[0],i);
            if(!q||c.x[0]==CurrentThread)return Service::Rejected;
            q->handle=false;if(q->state==State::Created)q->state=State::Exited;
            c.x[0]=0;break;
        }
        case 0x25: { // GetThreadId: x1 handle; result x0, ID x1.
            auto* q=Find(c.x[1],i);
            if(!q)return Service::Rejected;
            c.x[0]=0;c.x[1]=q->id;break;
        }
        default:return Service::Unsupported;
        }
        c.pending_svc=UINT64_MAX;return Service::Resume;
    }
    void Wake(uint64_t now) {
        for(auto& t:threads)if(t.state==State::Sleeping&&t.wake<=now)t.state=State::Runnable;
    }
};
} // namespace KartRuntime
