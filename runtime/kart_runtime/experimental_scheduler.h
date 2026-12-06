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
    enum class State {Empty,Created,Runnable,Sleeping,Waiting,Exited};
    static constexpr unsigned MaxEvents=32,MaxWait=64;
    static constexpr uint64_t TimedOut=0xea01,Cancelled=0xec01;
    enum class Service {Resume,Reschedule,ExitProcess,Unsupported,Rejected};
    struct Thread {
        GuestContextView context{};
        State state=State::Empty;
        uint64_t id=0,wake=0;
        bool handle=false;
        std::array<uint64_t,MaxWait> waits{};
        unsigned wait_count=0;
        bool cancel=false;
    };
    struct Event {uint64_t write=0,read=0;bool signaled=false;};
    std::array<Thread,MaxThreads> threads{};
    std::array<Event,MaxEvents> events{};
    Event* FindEvent(uint64_t id,bool write) {
        if(!id)return nullptr;
        for(auto& e:events)if((write?e.write:e.read)==id)return &e;
        return nullptr;
    }
    bool IsWaited(uint64_t id) const {
        for(const auto& t:threads)if(t.state==State::Waiting)
            for(unsigned j=0;j<t.wait_count;++j)if(t.waits[j]==id)return true;
        return false;
    }
    bool Waitable(uint64_t id,unsigned current) {
        return FindEvent(id,false)||Find(id,current);
    }
    bool Signaled(uint64_t id,unsigned current) {
        if(auto* e=FindEvent(id,false))return e->signaled;
        if(auto* t=Find(id,current))return t->state==State::Exited;
        return false;
    }
    void CompleteWait(Thread& t,uint64_t result,uint64_t index=0) {
        t.context.x[0]=result;
        if(!result)t.context.x[1]=index;
        t.context.pending_svc=UINT64_MAX;t.wait_count=0;t.state=State::Runnable;
    }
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
    template<class ValidEntry,class ValidStack,class InitTls,class ReadHandles>
    Service Dispatch(unsigned i,uint64_t now,ValidEntry valid_entry,ValidStack valid_stack,InitTls init_tls,ReadHandles read_handles) {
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
            t.state=State::Exited;c.pending_svc=UINT64_MAX;Wake(now);return Service::Reschedule;
        case 0xb: { // SleepThread: signed ns; zero/-1/-2 are yield variants.
            const uint64_t ns=c.x[0];
            if(ns&&ns<=INT64_MAX){
                t.wake=ns>UINT64_MAX-now?UINT64_MAX:now+ns;t.state=State::Sleeping;
            } else if(ns!=0&&ns!=UINT64_MAX&&ns!=UINT64_MAX-1)return Service::Rejected;
            c.pending_svc=UINT64_MAX;return Service::Reschedule;
        }
        case 0x11: { // SignalEvent: writable endpoint.
            auto* e=FindEvent(c.x[0],true);
            if(!e)return Service::Rejected;
            e->signaled=true;Wake(now);c.x[0]=0;break;
        }
        case 0x12: { // ClearEvent: writable or readable endpoint.
            auto* e=FindEvent(c.x[0],true);
            if(!e)e=FindEvent(c.x[0],false);
            if(!e)return Service::Rejected;
            e->signaled=false;c.x[0]=0;break;
        }
        case 0x17: { // ResetSignal: readable event; unsignaled is invalid state.
            auto* e=FindEvent(c.x[0],false);
            if(!e)return Service::Rejected;
            if(!e->signaled){c.x[0]=0xfa01;break;}
            e->signaled=false;c.x[0]=0;break;
        }
        case 0x18: { // WaitSynchronization: X1 handle array, X2 count, X3 timeout ns.
            const uint64_t count=c.x[2],timeout=c.x[3];
            if(count>MaxWait||(timeout>INT64_MAX&&timeout!=UINT64_MAX))return Service::Rejected;
            std::array<uint32_t,MaxWait> handles{};
            if(count&&!read_handles(c.x[1],handles.data(),static_cast<unsigned>(count)))return Service::Rejected;
            for(unsigned j=0;j<count;++j)
                if(!Waitable(handles[j],i)||handles[j]==CurrentThread)return Service::Rejected;
            if(t.cancel){t.cancel=false;CompleteWait(t,Cancelled);return Service::Resume;}
            for(unsigned j=0;j<count;++j)if(Signaled(handles[j],i)){
                CompleteWait(t,0,j);return Service::Resume;
            }
            if(!timeout){CompleteWait(t,TimedOut);return Service::Resume;}
            for(unsigned j=0;j<count;++j)t.waits[j]=handles[j];
            t.wait_count=static_cast<unsigned>(count);
            t.wake=timeout==UINT64_MAX||timeout>UINT64_MAX-now?UINT64_MAX:now+timeout;
            t.state=State::Waiting;c.pending_svc=UINT64_MAX;return Service::Reschedule;
        }
        case 0x19: { // CancelSynchronization
            auto* q=Find(c.x[0],i);
            if(!q||q->state==State::Exited)return Service::Rejected;
            if(q->state==State::Waiting)CompleteWait(*q,Cancelled);
            else q->cancel=true;
            c.x[0]=0;break;
        }
        case 0x45: { // CreateEvent: writable X1, readable X2.
            Event* e=nullptr;
            for(auto& candidate:events)if(!candidate.write&&!candidate.read){e=&candidate;break;}
            if(!e||next_id>=CurrentThread-1)return Service::Rejected;
            *e={next_id++,next_id++,false};c.x[0]=0;c.x[1]=e->write;c.x[2]=e->read;break;
        }
        case 0x16: { // CloseHandle
            // Closing a handle while another thread waits on it needs object
            // reference tracking. Reject that case rather than invalidate a wait.
            if(IsWaited(c.x[0]))return Service::Rejected;
            if(auto* e=FindEvent(c.x[0],true)){e->write=0;c.x[0]=0;break;}
            if(auto* e=FindEvent(c.x[0],false)){e->read=0;c.x[0]=0;break;}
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
        for(unsigned i=0;i<MaxThreads;++i){
            auto& t=threads[i];
            if(t.state==State::Sleeping&&t.wake<=now)t.state=State::Runnable;
            if(t.state!=State::Waiting)continue;
            for(unsigned j=0;j<t.wait_count;++j)
                if(Signaled(t.waits[j],i)){CompleteWait(t,0,j);break;}
            if(t.state==State::Waiting&&t.wake<=now)CompleteWait(t,TimedOut);
        }
    }
};
} // namespace KartRuntime
