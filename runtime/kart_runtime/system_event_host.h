// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once

#include <atomic>
#include <cstdint>
#include <optional>

namespace KartRuntime {
// ABI6 SE1 candidate event bridge. No guest state mutation or runtime decode.
// One mailbox per executing guest thread. Its owner must consume a fault at
// the dispatch boundary before resuming that thread; never discard it and
// retry the faulting instruction. Memory/device backends must attest the
// actual operation's completion or return an explicit fault/rejection.
class SystemEventHost final {
public:
    static constexpr unsigned Feature = 1u << 7;
    static constexpr int FaultHalt = 5;
    static constexpr uint64_t Limit = uint64_t{1} << 39;
    static constexpr uint64_t CacheLine = 64; // negotiated Cortex-A57 CTR_EL0
    enum class Operation : unsigned { DsbSy=1, DsbIsh, Isb, DcCivac, DcCvau, IcIvau, Undefined, ExclusiveLoad, ExclusiveStore, DataLoad, DataStore };
    enum class Status : unsigned { Rejected=0, Retired=1, FaultQueued=2 };
    enum class CacheResult { Completed, TranslationFault, PermissionFault, Rejected };
    enum class FaultKind { UndefinedInstruction, Translation, Permission, Alignment };
    struct Fault {
        FaultKind kind;
        Operation operation;
        uint64_t pc;
        uint32_t word;
        uint64_t address;
    };
    struct Backend {
        void* user;
        // Return success only after required synchronization/ordering,
        // including device work if applicable. ISB must synchronize the
        // host's instruction-view contract. No unconditional dummy ack.
        bool (*barrier)(void*,Operation) noexcept;
        // Translate/check the ORIGINAL address, perform the requested
        // maintenance for the aligned line and invalidate ALL relevant
        // code-guard aliases for IcIvau. A failed operation must not commit.
        CacheResult (*cache)(void*,Operation,uint64_t address,uint64_t line) noexcept;
    };
    explicit SystemEventHost(Backend backend) noexcept : backend_(backend) {}
    SystemEventHost(const SystemEventHost&)=delete;
    SystemEventHost& operator=(const SystemEventHost&)=delete;

    [[nodiscard]] Status Dispatch(unsigned op,uint64_t pc,uint32_t word,uint64_t address) noexcept {
        if(pending_ || pc>=Limit || (pc&3) || op<1 || op>11)
            return Status::Rejected;
        const auto operation=static_cast<Operation>(op);
        if(op>=8){
            // Cold fault path only: independently validate the encoding and
            // required alignment before accepting a generated fault event.
            const unsigned size=AlignmentWidth(operation,word);
            if(!size||!(address&(size-1)))return Status::Rejected;
            return Queue(FaultKind::Alignment,operation,pc,word,address);
        }
        if(operation==Operation::Undefined){
            if(address)return Status::Rejected;
            return Queue(FaultKind::UndefinedInstruction,operation,pc,word,0);
        }
        if(op<=3){
            if(address||!backend_.barrier||!backend_.barrier(backend_.user,operation))
                return Status::Rejected;
            std::atomic_thread_fence(std::memory_order_seq_cst);
            return Status::Retired;
        }
        // Do not silently mask addresses to 39 bits. The backend owns guest
        // VA translation (including tags if the actual guest configuration
        // permits them), permission checks and physical alias invalidation.
        if(!backend_.cache)return Status::Rejected;
        switch(backend_.cache(backend_.user,operation,address,address&~(CacheLine-1))){
        case CacheResult::Completed:
            std::atomic_thread_fence(std::memory_order_seq_cst);
            return Status::Retired;
        case CacheResult::TranslationFault:
            return Queue(FaultKind::Translation,operation,pc,word,address);
        case CacheResult::PermissionFault:
            return Queue(FaultKind::Permission,operation,pc,word,address);
        default:return Status::Rejected;
        }
    }
    // Host-side memory callbacks report only an already-determined fault.
    // The original SE1 operations 1..7 retain their existing semantics.
    [[nodiscard]] Status RecordExclusiveFault(FaultKind kind,Operation op,uint64_t pc,
                                               uint32_t word,uint64_t address) noexcept {
        if(pending_||pc>=Limit||(pc&3)||
           (op!=Operation::ExclusiveLoad&&op!=Operation::ExclusiveStore)||
           (kind!=FaultKind::Translation&&kind!=FaultKind::Permission&&kind!=FaultKind::Alignment))
            return Status::Rejected;
        return Queue(kind,op,pc,word,address);
    }
    [[nodiscard]] Status RecordDataFault(FaultKind kind,Operation op,uint64_t pc,
                                           uint32_t word,uint64_t address) noexcept {
        if(pending_||pc>=Limit||(pc&3)||
           (op!=Operation::DataLoad&&op!=Operation::DataStore)||
           (kind!=FaultKind::Translation&&kind!=FaultKind::Permission))
            return Status::Rejected;
        return Queue(kind,op,pc,word,address);
    }
    [[nodiscard]] const std::optional<Fault>& Pending() const noexcept {return pending_;}
    // Called only after native execution returns and the kernel accepts
    // ownership of this exact event. No automatic resume or fake delivery.
    [[nodiscard]] std::optional<Fault> Take() noexcept {
        auto fault=pending_;pending_.reset();return fault;
    }
private:
    static unsigned AlignmentWidth(Operation op,uint32_t word) noexcept {
        const auto scalar=word&0x3ffffc00u;
        const auto store=word&0x3fe0fc00u;
        const auto pair_load=word&0xbfff8000u;
        const auto pair_store=word&0xbfe08000u;
        const unsigned size=1u<<(word>>30);
        const unsigned rt=word&31u,rn=(word>>5)&31u,rt2=(word>>10)&31u,rs=(word>>16)&31u;
        switch(op){
        case Operation::DataLoad:return scalar==0x08dffc00u?size:0;
        case Operation::DataStore:return scalar==0x089ffc00u?size:0;
        case Operation::ExclusiveLoad:
            if(scalar==0x085f7c00u||scalar==0x085ffc00u)return size;
            if((pair_load==0x887f0000u||pair_load==0x887f8000u)&&rt!=rt2)
                return 8u<<((word>>30)&1u);
            return 0;
        case Operation::ExclusiveStore:
            if(rs!=31u&&(rs==rt||rs==rn))return 0;
            if(store==0x08007c00u||store==0x0800fc00u)return size;
            if((pair_store==0x88200000u||pair_store==0x88208000u)&&(rs==31u||rs!=rt2))
                return 8u<<((word>>30)&1u);
            return 0;
        default:return 0;
        }
    }
    Status Queue(FaultKind kind,Operation op,uint64_t pc,uint32_t word,uint64_t address) noexcept {
        pending_=Fault{kind,op,pc,word,address};return Status::FaultQueued;
    }
    Backend backend_;
    std::optional<Fault> pending_;
};
} // namespace KartRuntime
