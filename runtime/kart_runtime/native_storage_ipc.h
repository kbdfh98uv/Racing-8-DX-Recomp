// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "native_romfs.h"
#include "guest_context_abi.h"
#include <array>
#include <cstring>
#include <span>
namespace KartRuntime {
// Restricted HIPC/CMIF storage service path, including bounded domain objects. No TIPC, incoming handles,
// arbitrary service names, C/X/A/W buffers, or fake replies to unknown commands.
class NativeStorageIpc {
    enum class Kind {Empty,Sm,Fsp,Storage};
    struct Object {uint32_t id=0;Kind kind=Kind::Empty;bool initialized=false;};
    struct Session {
        uint32_t id=0;Kind kind=Kind::Empty;bool initialized=false;
        bool domain=false;uint32_t next_object=1;
        std::array<Object,32> objects{};
        Object* FindObject(uint32_t id){
            if(id)for(auto& o:objects)if(o.id==id)return &o;
            return nullptr;
        }
        uint32_t NewObject(Kind k,bool init=false){
            for(auto& o:objects)if(!o.id&&next_object!=UINT32_MAX){
                o={next_object++,k,init};return o.id;
            }
            return 0;
        }
    };
    std::array<Session,32> sessions_{};
    uint32_t next_=0x40000000;
    NativeRomFs& rom_;
    Session* Find(uint64_t id) {
        for(auto& s:sessions_)if(s.id&&s.id==id)return &s;
        return nullptr;
    }
    uint32_t Create(Kind kind) {
        for(auto& s:sessions_)if(!s.id&&next_<0x7fff0000){
            s={};s.id=next_++;s.kind=kind;return s.id;
        }
        return 0;
    }
    using Packet=std::array<uint32_t,64>;
    static uint64_t Pair(const Packet& p,unsigned i){return p[i]|(uint64_t(p[i+1])<<32);}
    static void Reply(Packet& p,uint32_t handle=0,bool size=false,uint64_t value=0) {
        p={};p[1]=(size?10u:8u)|(handle?0x80000000u:0);
        if(handle){p[2]=0x20;p[3]=handle;}
        p[4]=0x4f434653; // SFCO; version/result/token remain zero.
        if(size){p[8]=static_cast<uint32_t>(value);p[9]=static_cast<uint32_t>(value>>32);}
    }
    static void DomainReply(Packet& p,uint32_t object,bool size,uint64_t value){
        p={};p[1]=12+(object?1:0)+(size?2:0);
        p[4]=object?1:0; // Domain output header
        p[8]=0x4f434653;
        unsigned cursor=12;
        if(size){p[cursor++]=static_cast<uint32_t>(value);p[cursor++]=static_cast<uint32_t>(value>>32);}
        if(object)p[cursor]=object;
    }
public:
    enum class Result {Resume,Unsupported,Rejected};
    explicit NativeStorageIpc(NativeRomFs& rom):rom_(rom){}
    bool Owns(uint64_t id){return Find(id)!=nullptr;}
    bool Close(uint64_t id){if(auto* s=Find(id)){*s={};return true;}return false;}
    // Access(addr,len,permission) returns a host pointer only after validating
    // the whole guest range; permission 1=read, 2=write.
    template<class Access>
    Result Connect(GuestContextView& c,Access access) {
        const auto* name=access(c.x[1],4,1);
        if(!name||std::memcmp(name,"sm:\0",4))return Result::Unsupported;
        const auto id=Create(Kind::Sm);
        if(!id)return Result::Rejected;
        c.x[0]=0;c.x[1]=id;return Result::Resume;
    }
    template<class Access>
    Result Send(GuestContextView& c,Access access) {
        auto* session=Find(c.x[0]);
        if(!session)return Result::Rejected;
        auto* tls=access(c.tpidrro_el0,256,1);
        if(!tls||!access(c.tpidrro_el0,256,2)||(c.tpidrro_el0&15))return Result::Rejected;
        Packet p{};std::memcpy(p.data(),tls,256);
        if(p[0]==2){ // close command; no CMIF body
            Close(c.x[0]);c.x[0]=0;return Result::Resume;
        }
        const uint32_t type=p[0]&0xffff;
        if(type!=4&&type!=5)return Result::Unsupported; // request or control
        const unsigned nx=(p[0]>>16)&15,na=(p[0]>>20)&15,nb=(p[0]>>24)&15,nw=p[0]>>28;
        if(nx||na||nw||nb>1||(p[1]&0x7ffffc00u))return Result::Unsupported;
        unsigned cursor=2;bool pid=false;
        if(p[1]>>31){
            if(p[cursor]!=1)return Result::Unsupported;
            pid=true;cursor+=3; // kernel supplies process ID; ignore untrusted input
        }
        uint64_t buffer=0,capacity=0;
        if(nb){
            const uint32_t high=p[cursor+2];
            if((high&3)>1||(high&0x00ffffe0u))return Result::Unsupported;
            capacity=p[cursor]|(uint64_t((high>>24)&15)<<32);
            buffer=p[cursor+1]|(uint64_t(high>>28)<<32)|(uint64_t((high>>2)&7)<<36);
            cursor+=3;
        }
        const unsigned words=p[1]&1023;unsigned raw_end=cursor+words;
        cursor=(cursor+3)&~3u;
        if(raw_end>64||cursor+4>raw_end)return Result::Rejected;
        if(type==5){
            if(pid||nb||p[cursor]!=0x49434653||p[cursor+1]||p[cursor+3])return Result::Rejected;
            // ConvertCurrentObjectToDomain (0): the session retains its handle.
            if(p[cursor+2]!=0||session->domain||session->kind==Kind::Sm)return Result::Unsupported;
            const uint32_t id=session->NewObject(session->kind,session->initialized);
            if(!id)return Result::Rejected;
            session->domain=true;
            Reply(p,0,true,id);p[1]=9; // u32 object ID rather than u64
            std::memcpy(tls,p.data(),256);c.x[0]=0;return Result::Resume;
        }
        Object* object=nullptr;
        if(session->domain){
            const uint32_t domain_header=p[cursor],target=p[cursor+1];
            const unsigned command=domain_header&255,input_objects=(domain_header>>8)&255,data_size=domain_header>>16;
            if(input_objects||p[cursor+2]||p[cursor+3])return Result::Unsupported;
            object=session->FindObject(target);
            if(!object)return Result::Rejected;
            cursor+=4;
            if(command==2){
                if(data_size||nb||pid)return Result::Rejected;
                *object={};p={};std::memcpy(tls,p.data(),256);c.x[0]=0;return Result::Resume;
            }
            if(command!=1||data_size<16||(data_size&3)||data_size/4>raw_end-cursor)return Result::Rejected;
            // CMIF body length excludes HIPC alignment padding and object IDs.
            raw_end=cursor+data_size/4;
        }
        if(cursor+4>raw_end||p[cursor]!=0x49434653||p[cursor+1]!=0)return Result::Rejected;
        const uint32_t cmd=p[cursor+2];
        if(p[cursor+3])return Result::Unsupported;
        cursor+=4;
        uint32_t handle=0;bool has_size=false;uint64_t value=0;
        const Kind kind=object?object->kind:session->kind;
        bool& initialized=object?object->initialized:session->initialized;
        if(kind==Kind::Sm){
            if(nb)return Result::Unsupported;
            if(cmd==0){
                if(!pid||raw_end-cursor<2)return Result::Rejected;
                initialized=true;
            }else if(cmd==1){
                if(!initialized||pid||raw_end-cursor<2)return Result::Rejected;
                constexpr char name[8]={'f','s','p','-','s','r','v','\0'};
                if(std::memcmp(p.data()+cursor,name,8))return Result::Unsupported;
                handle=Create(Kind::Fsp);if(!handle)return Result::Rejected;
            }else return Result::Unsupported;
        }else if(kind==Kind::Fsp){
            if(nb)return Result::Unsupported;
            if(cmd==1){
                if(!pid||raw_end-cursor<2)return Result::Rejected;
                initialized=true;
            }else if(cmd==200){
                if(!initialized||pid)return Result::Rejected;
                handle=object?session->NewObject(Kind::Storage):Create(Kind::Storage);if(!handle)return Result::Rejected;
            }else return Result::Unsupported;
        }else if(kind==Kind::Storage){
            if(pid)return Result::Unsupported;
            if(cmd==4&&!nb){has_size=true;value=rom_.RawSize();}
            else if(cmd==0&&nb){
                if(raw_end-cursor<4)return Result::Rejected;
                const uint64_t offset=Pair(p,cursor),length=Pair(p,cursor+2);
                // Bound per-request I/O and reject TLS overlap. No partial success.
                if(length>capacity||length>4*1024*1024||offset>rom_.RawSize()||length>rom_.RawSize()-offset)return Result::Rejected;
                if(length){
                    auto* dst=access(buffer,length,2);
                    if(!dst||(buffer<c.tpidrro_el0+256&&c.tpidrro_el0<buffer+length))return Result::Rejected;
                    try{rom_.ReadRaw(offset,std::span(dst,static_cast<size_t>(length)));}
                    catch(const std::runtime_error&){return Result::Rejected;}
                }
            }else return Result::Unsupported;
        }else return Result::Rejected;
        if(object)DomainReply(p,handle,has_size,value);else Reply(p,handle,has_size,value);
        std::memcpy(tls,p.data(),256);
        c.x[0]=0;return Result::Resume;
    }
};
} // namespace KartRuntime
