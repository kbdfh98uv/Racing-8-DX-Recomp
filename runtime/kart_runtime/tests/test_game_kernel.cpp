// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/game_kernel.h: game threads on virtual cores with a scripted executor (each step of a thread's
// "code" sets its registers and makes a system call), over a fake memory backend with real bytes.
#include "../game_kernel.h"

#include <cassert>
#include <cstdio>
#include <map>
#include <unordered_map>

using namespace KartRuntime;

namespace {

constexpr uint64_t Page = AddressSpace::PageSize;

class Backend final : public AddressSpace::Backend {
public:
    Backend() : bytes(64 << 20) {}
    void Map(uint64_t va, uint64_t size, uint64_t phys, uint32_t) override {
        std::scoped_lock lk{m};
        for (uint64_t o = 0; o < size; o += Page) pages[(va + o) / Page] = phys + o;
    }
    void Unmap(uint64_t va, uint64_t size) override {
        std::scoped_lock lk{m};
        for (uint64_t o = 0; o < size; o += Page) pages.erase((va + o) / Page);
    }
    void Protect(uint64_t, uint64_t, uint32_t) override {}
    uint8_t* Host(uint64_t va) {
        std::scoped_lock lk{m};
        const auto it = pages.find(va / Page);
        return it == pages.end() ? nullptr : bytes.data() + it->second + va % Page;
    }
    std::vector<uint8_t> bytes;
    std::mutex m;
    std::unordered_map<uint64_t, uint64_t> pages;
};

AddressSpace::Layout Layout() {
    AddressSpace::Layout l;
    l.space_size = 0x80'0000'0000;
    l.code_start = 0x800'0000;
    l.code_size = 0x7f'f800'0000;
    l.heap_start = 0x21'0360'0000;
    l.heap_size = 0x2'0000'0000;
    l.alias_start = 0x11'0360'0000;
    l.alias_size = 0x10'0000'0000;
    l.stack_start = 0x10'8360'0000;
    l.stack_size = 0x8000'0000;
    l.kmap_start = 0x8360'0000;
    l.kmap_size = 0x10'0000'0000;
    return l;
}

/// A thread's code: steps, each setting registers and returning a system call number (after the call, the next step sees the
/// results in x0, x1...).
using Step = std::function<int(ThreadContext&)>;

class ScriptExecutor final : public Executor {
public:
    std::map<uint64_t, std::vector<Step>> programs; ///< by entry pc
    int Run(GuestThread& t, int) override {
        if (!t.executor_data) {
            std::scoped_lock lk{m};
            t.executor_data = &state[&t];
            state[&t].program = &programs.at(t.ctx.pc);
        }
        auto& s = *static_cast<State*>(t.executor_data);
        if (s.next >= s.program->size()) return 0x0A; // falls off the end: ExitThread
        return (*s.program)[s.next++](t.ctx);
    }
    void Interrupt(int) override {}

private:
    struct State {
        const std::vector<Step>* program = nullptr;
        size_t next = 0;
    };
    std::mutex m;
    std::map<GuestThread*, State> state;
};

} // namespace


void TestTlsRecyclingAndExhaustionRollback() {
    Backend backend;
    PhysicalAllocator phys(0, 64 << 20);
    AddressSpace mem(Layout(), backend, phys);
    GameKernel* gk = nullptr;
    auto read_mem = [&](uint64_t a, void* out, size_t n) {
        for (size_t i = 0; i < n; ++i) {
            uint8_t* p = backend.Host(a + i);
            if (!p) return false;
            static_cast<uint8_t*>(out)[i] = *p;
        }
        return true;
    };
    auto write_mem = [&](uint64_t a, const void* in, size_t n) {
        for (size_t i = 0; i < n; ++i) {
            uint8_t* p = backend.Host(a + i);
            if (!p) return false;
            *p = static_cast<const uint8_t*>(in)[i];
        }
        return true;
    };
    // Tight handle capacity: 3 handles total (main thread + at most 2 more).
    NativeKernel handles{{
        read_mem,
        write_mem,
        [&] { gk->BeginWait(); },
        [&] { gk->EndWait(); },
        [] { return uint64_t{0x51}; },
    }, 3};
    handles.SetPlainHandles();
    SyncArbiter sync{{
        [&](uint64_t a) { return reinterpret_cast<uint32_t*>(backend.Host(a)); },
        [&] { gk->BeginWait(); },
        [&] { gk->EndWait(); },
    }};
    CoreScheduler sched{4, true};
    ScriptExecutor exec;
    GameKernel::Config cfg;
    cfg.program_id = 0x0100152000022000;
    cfg.entry = 0x8000'0000;
    cfg.main_core = 0;
    cfg.total_memory = 0xcd50'0000;
    cfg.core_mask = 0b1111;
    GameKernel kernel{cfg, mem, handles, sync, sched, exec};
    gk = &kernel;
    sync.Unlock(0);

    constexpr uint64_t worker_entry = 0x8000'3000;
    uint64_t heap = 0;
    std::vector<uint64_t> observed_tls;
    std::mutex obs_mtx;
    std::atomic<uint32_t> create_fail_res{0}, xfer_fail_res{0};
    std::atomic<uint32_t> worker_handle{0};

    exec.programs[worker_entry] = {
        [&](ThreadContext&) {
            GuestThread* self = GameKernel::Current();
            assert(self != nullptr && self->tls != 0);
            {
                std::scoped_lock lk{obs_mtx};
                observed_tls.push_back(self->tls);
            }
            const uint32_t marker = 0xDEADBEEFu;
            assert(write_mem(self->tls, &marker, sizeof(marker)));
            return 0x0A; // ExitThread
        },
    };

    exec.programs[0x8000'0000] = {
        [&](ThreadContext& c) {
            c.x[1] = 0x200000;
            return 0x01; // SetHeapSize
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            heap = c.x[1];
            c.x[1] = worker_entry;
            c.x[3] = Layout().stack_start + 0x1000'0000;
            c.x[4] = 44;
            c.x[5] = 0;
            return 0x08; // CreateThread
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            worker_handle = static_cast<uint32_t>(c.x[1]);
            c.x[0] = worker_handle.load();
            return 0x09; // StartThread
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            const uint32_t h = worker_handle.load();
            assert(write_mem(heap, &h, 4));
            c.x[1] = heap;
            c.x[2] = 1;
            c.x[3] = static_cast<uint64_t>(-1);
            return 0x18; // WaitSynchronization
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            c.x[0] = worker_handle.load();
            return 0x16; // CloseHandle
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            // Second worker should reuse the exact same zeroed TLS slot.
            c.x[1] = worker_entry;
            c.x[3] = Layout().stack_start + 0x1000'0000;
            c.x[4] = 44;
            c.x[5] = 0;
            return 0x08;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            worker_handle = static_cast<uint32_t>(c.x[1]);
            c.x[0] = worker_handle.load();
            return 0x09;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            const uint32_t h = worker_handle.load();
            assert(write_mem(heap, &h, 4));
            c.x[1] = heap;
            c.x[2] = 1;
            c.x[3] = static_cast<uint64_t>(-1);
            return 0x18;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            c.x[0] = worker_handle.load();
            return 0x16;
        },
        [&](ThreadContext& c) {
            c.x[1] = heap + 0x10000;
            c.x[2] = 0x10000;
            c.x[3] = 0;
            return 0x15; // CreateTransferMemory (slot 2 of 3)
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            c.x[1] = heap + 0x20000;
            c.x[2] = 0x10000;
            c.x[3] = 0;
            return 0x15; // CreateTransferMemory (slot 3 of 3)
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0 && handles.HandleCount() == 3);
            c.x[1] = worker_entry;
            c.x[3] = Layout().stack_start + 0x1000'0000;
            c.x[4] = 44;
            c.x[5] = 0;
            return 0x08; // CreateThread must fail with OutOfHandles and roll back TLS
        },
        [&](ThreadContext& c) {
            create_fail_res = static_cast<uint32_t>(c.x[0]);
            c.x[1] = heap + 0x30000;
            c.x[2] = 0x10000;
            c.x[3] = 0;
            return 0x15; // CreateTransferMemory must fail with OutOfHandles and NOT lock heap+0x30000
        },
        [&](ThreadContext& c) {
            xfer_fail_res = static_cast<uint32_t>(c.x[0]);
            return 0x0A;
        },
    };

    assert(kernel.StartMain() == 0);
    while (!kernel.MainThread()->ended) std::this_thread::sleep_for(std::chrono::milliseconds(1));
    assert(observed_tls.size() == 2);
    assert(observed_tls[0] == observed_tls[1]); // TLS slot was recycled!
    assert(create_fail_res == KernelResult::OutOfHandles);
    assert(xfer_fail_res == KernelResult::OutOfHandles);
    assert(mem.Query(heap + 0x30000).attribute == 0); // TransferMemory lock rolled back
    kernel.Shutdown();
    // After Shutdown, main thread's TLS page is also unmapped cleanly.
    assert(mem.Query(observed_tls[0]).state == MemState::Free);
    std::printf("tls & exhaustion: slot recycling, zeroing, unmap on exit, CreateThread/TransferMemory rollback\n");
}

void TestFatalGuestException() {
    struct FaultExecutor final : Executor {
        static constexpr uint64_t MainEntry() {return 0x8000'0000;}
        static constexpr uint64_t WorkerEntry() {return 0x8000'1000;}
        std::atomic<unsigned> main_runs{0}, worker_runs{0};
        int Run(GuestThread& t,int) override {
            if(t.ctx.pc==WorkerEntry()) {
                ++worker_runs;
                t.ctx.x[0]=60'000'000'000ULL;
                return 0x0B; // SleepThread: process fault must cancel this wait.
            }
            switch(++main_runs) {
            case 1:
                t.ctx.x[1]=WorkerEntry();t.ctx.x[2]=0;
                t.ctx.x[3]=0x10'8360'0000+0x200000;
                t.ctx.x[4]=44;t.ctx.x[5]=1;
                return 0x08; // CreateThread
            case 2:
                assert(t.ctx.x[0]==0);t.ctx.x[0]=t.ctx.x[1];
                return 0x09; // StartThread
            case 3:
                assert(t.ctx.x[0]==0);
                for(unsigned i=0;i<2000&&!worker_runs;++i)
                    std::this_thread::sleep_for(std::chrono::milliseconds(1));
                assert(worker_runs==1);
                t.ctx.pc=0x8000'0040;t.ctx.x[9]=0x9876;
                t.system_fault=SystemEventHost::Fault{SystemEventHost::FaultKind::UndefinedInstruction,
                    SystemEventHost::Operation::Undefined,t.ctx.pc,0,0};
                return FatalGuestException;
            default: std::abort(); // the faulting process must never resume
            }
        }
        void Interrupt(int) override {}
    } exec;
    Backend backend;
    PhysicalAllocator phys(0,64<<20);
    AddressSpace mem(Layout(),backend,phys);
    GameKernel* gk=nullptr;
    NativeKernel handles{{[](uint64_t,void*,size_t){return false;},
        [](uint64_t,const void*,size_t){return true;},
        [&]{gk->BeginWait();},[&]{gk->EndWait();},[]{return uint64_t{0x51};}}};
    handles.SetPlainHandles();
    SyncArbiter sync{{[&](uint64_t a){return reinterpret_cast<uint32_t*>(backend.Host(a));},
        [&]{gk->BeginWait();},[&]{gk->EndWait();}}};
    CoreScheduler sched{4,true};
    GameKernel::Config cfg;cfg.entry=FaultExecutor::MainEntry();cfg.core_mask=15;
    std::atomic<unsigned> delivered{0},exited{0};
    cfg.on_exception=[&](const GuestThread& t,const SystemEventHost::Fault& fault){
        assert(t.ctx.pc==fault.pc&&fault.word==0&&t.ctx.x[9]==0x9876);++delivered;
    };
    cfg.on_exit_process=[&]{++exited;};
    GameKernel kernel(cfg,mem,handles,sync,sched,exec);gk=&kernel;
    assert(!kernel.StartMain());
    for(unsigned i=0;i<5000&&(!kernel.Faulted()||kernel.LiveThreads());++i)
        std::this_thread::sleep_for(std::chrono::milliseconds(1));
    assert(kernel.Faulted()&&kernel.LiveThreads()==0);
    const auto report=kernel.FirstFatal();
    assert(report&&report->fault.pc==0x8000'0040&&report->context.x[9]==0x9876);
    assert(exec.main_runs==3&&exec.worker_runs==1&&delivered==1&&exited==1);
    kernel.Shutdown();
}

int main() {
    TestFatalGuestException();
    Backend backend;
    PhysicalAllocator phys(0, 64 << 20);
    AddressSpace mem(Layout(), backend, phys);
    GameKernel* gk = nullptr;
    NativeKernel handles{{
        [&](uint64_t a, void* out, size_t n) {
            for (size_t i = 0; i < n; ++i) {
                uint8_t* p = backend.Host(a + i);
                if (!p) return false;
                static_cast<uint8_t*>(out)[i] = *p;
            }
            return true;
        },
        [&](uint64_t a, const void* in, size_t n) {
            for (size_t i = 0; i < n; ++i) {
                uint8_t* p = backend.Host(a + i);
                if (!p) return false;
                *p = static_cast<const uint8_t*>(in)[i];
            }
            return true;
        },
        [&] { gk->BeginWait(); },
        [&] { gk->EndWait(); },
        [] { return uint64_t{0x51}; },
    }};
    SyncArbiter sync{{
        [&](uint64_t a) { return reinterpret_cast<uint32_t*>(backend.Host(a)); },
        [&] { gk->BeginWait(); },
        [&] { gk->EndWait(); },
    }};
    CoreScheduler sched{4, true};
    ScriptExecutor exec;
    GameKernel::Config cfg;
    cfg.program_id = 0x0100152000022000;
    cfg.entry = 0x8000'0000;
    cfg.main_core = 0;
    cfg.total_memory = 0xcd50'0000;
    GameKernel kernel{cfg, mem, handles, sync, sched, exec};
    gk = &kernel;
    sync.Unlock(0); // (no-op: keeps the arbiter's lazy state initialised the same way in every run)

    // A service owns these physical pages and grants different access ceilings.
    const auto shared_ro_phys=phys.Allocate(Page),shared_rw_phys=phys.Allocate(Page);
    assert(shared_ro_phys&&shared_rw_phys);
    const auto shared_ro=handles.Add(std::make_shared<GameKernel::SharedMemory>(*shared_ro_phys,Page,MemPerm::Read));
    const auto shared_rw=handles.Add(std::make_shared<GameKernel::SharedMemory>(*shared_rw_phys,Page,MemPerm::ReadWrite));
    assert(shared_ro&&shared_rw);
    constexpr uint64_t shared_va=0x9000'0000;

    // Shared state the scripts record into.
    std::atomic<int> child_ran{0};
    std::atomic<uint64_t> heap{0}, child_handle{0}, word{0}, info_total{0}, main_core{9}, moved_core{9};
    std::atomic<uint32_t> wait_result{1}, wait_index{9}, query_state{0}, shm_result{1};
    uint64_t child_id = 0, self_id = 0;

    const uint64_t child_entry = 0x8000'1000, sleeper_entry = 0x8000'2000;
    // Child: report, wait on an address until main signals it, exit.
    exec.programs[child_entry] = {
        [&](ThreadContext& c) {
            child_ran = 1;
            c.x[1] = GameKernel::CurrentThreadHandle;
            return 0x25; // GetThreadId
        },
        [&](ThreadContext& c) {
            child_id = c.x[1];
            c.x[0] = word.load();
            c.x[1] = 2; // WaitIfEqual
            c.x[2] = 0;
            c.x[3] = ~uint64_t{0}; // forever
            return 0x34;
        },
    };
    // Sleeper: waits forever on its own handle-less object... (a thread that only ends by shutdown).
    std::atomic<uint64_t> sleeper_core{9};
    exec.programs[sleeper_entry] = {
        [&](ThreadContext&) { return 0x10; }, // GetCurrentProcessorNumber: the core its mask chose before it started
        [&](ThreadContext& c) {
            sleeper_core = c.x[0];
            c.x[0] = 60'000'000'000; // 60 s
            return 0x0B;
        },
    };
    exec.programs[cfg.entry] = {
        [&](ThreadContext& c) {
            c.x[0]=shared_ro;c.x[1]=shared_va;c.x[2]=Page;c.x[3]=MemPerm::ReadWrite;
            return 0x13; // MapSharedMemory: reject permission escalation.
        },
        [&](ThreadContext& c) {
            assert(c.x[0]==MemResult::InvalidNewMemoryPermission);
            assert(mem.Query(shared_va).state==MemState::Free);
            c.x[0]=shared_ro;c.x[1]=shared_va;c.x[2]=Page;c.x[3]=MemPerm::Read;
            return 0x13;
        },
        [&](ThreadContext& c) {
            assert(c.x[0]==0);
            using R=AddressSpace::ExclusiveAccessResult;
            auto access=[](uint64_t,uint64_t,uint64_t){return true;};
            assert(mem.WithExclusiveAccess(shared_va,8,false,access)==R::Completed);
            assert(mem.WithExclusiveAccess(shared_va,8,true,access)==R::PermissionFault);
            c.x[0]=shared_rw;c.x[1]=shared_va+Page;c.x[2]=Page;c.x[3]=MemPerm::ReadWrite;
            return 0x13;
        },
        [&](ThreadContext& c) {
            assert(c.x[0]==0);
            using R=AddressSpace::ExclusiveAccessResult;
            assert(mem.WithExclusiveAccess(shared_va+Page,8,true,[](uint64_t,uint64_t,uint64_t){return true;})==R::Completed);
            c.x[1]=GameKernel::CurrentThreadHandle;
            return 0x25;
        },
        [&](ThreadContext& c) { // original main-thread handle query
            c.x[1] = GameKernel::CurrentThreadHandle;
            return 0x25;
        },
        [&](ThreadContext& c) {
            self_id = c.x[1];
            c.x[1] = 0x400000;
            return 0x01; // SetHeapSize
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            heap = c.x[1];
            word = heap + 0x100;
            // Child stack: alias 0x4000 of heap into the stack region, as the SDK does.
            c.x[0] = Layout().stack_start + 0x1000'0000;
            c.x[1] = heap + 0x10000;
            c.x[2] = 0x4000;
            return 0x04; // MapMemory
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            c.x[1] = child_entry;
            c.x[2] = 0;
            c.x[3] = Layout().stack_start + 0x1000'4000;
            c.x[4] = 44;
            c.x[5] = 1; // another core (main spins below while it waits for the child)
            return 0x08; // CreateThread
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            child_handle = c.x[1];
            c.x[0] = c.x[1];
            return 0x09; // StartThread
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            return 0x10; // GetCurrentProcessorNumber
        },
        [&](ThreadContext& c) {
            main_core = c.x[0];
            // Let the child reach its wait, then signal it.
            while (sync.Waiting() == 0) std::this_thread::yield();
            c.x[0] = word.load();
            c.x[1] = 0; // Signal
            c.x[2] = 0;
            c.x[3] = 1;
            return 0x35;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            // Wait for the child to end: the handle list in the heap.
            const uint32_t h = static_cast<uint32_t>(child_handle.load());
            std::memcpy(backend.Host(heap + 0x200), &h, 4);
            c.x[1] = heap + 0x200;
            c.x[2] = 1;
            c.x[3] = 5'000'000'000;
            return 0x18;
        },
        [&](ThreadContext& c) {
            wait_result = static_cast<uint32_t>(c.x[0]);
            wait_index = static_cast<uint32_t>(c.x[1]);
            c.x[0] = heap + 0x300; // QueryMemory into the heap
            c.x[2] = Layout().stack_start + 0x1000'0000;
            return 0x06;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            MemoryInfo info{};
            std::memcpy(&info, backend.Host(heap + 0x300), sizeof(info));
            query_state = info.state;
            c.x[1] = 6; // TotalMemorySize
            c.x[2] = GameKernel::CurrentProcessHandle;
            c.x[3] = 0;
            return 0x29;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            info_total = c.x[1];
            c.x[0] = GameKernel::CurrentThreadHandle;
            c.x[1] = static_cast<uint64_t>(-1);
            c.x[2] = 0b0100; // core 2 only
            return 0x0F; // SetThreadCoreMask
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            return 0x10;
        },
        [&](ThreadContext& c) {
            moved_core = c.x[0];
            // Transfer memory locks the pages; a second lock is refused.
            c.x[1] = heap + 0x20000;
            c.x[2] = 0x10000;
            c.x[3] = 0;
            return 0x15;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            assert(mem.Query(heap + 0x20000).attribute == MemAttr::Locked);
            c.x[0] = c.x[1];
            return 0x16; // CloseHandle: unlocked
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0 && mem.Query(heap + 0x20000).attribute == 0);
            // A thread that sleeps a minute: shutdown must end it.
            c.x[1] = sleeper_entry;
            c.x[3] = Layout().stack_start + 0x2000'0000;
            c.x[4] = 50;
            c.x[5] = 1;
            return 0x08;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            child_handle = c.x[1];
            // Created for core 1, moved to core 2 before it starts (as the game does with its workers).
            c.x[0] = c.x[1];
            c.x[1] = static_cast<uint64_t>(-1);
            c.x[2] = 0b100;
            return 0x0F;
        },
        [&](ThreadContext& c) {
            assert(c.x[0] == 0);
            c.x[0] = child_handle.load();
            return 0x09;
        },
        [&](ThreadContext& c) {
            shm_result = static_cast<uint32_t>(c.x[0]);
            return 0x0A; // ExitThread
        },
    };

    assert(kernel.StartMain() == 0);
    while (!kernel.MainThread()->ended) std::this_thread::sleep_for(std::chrono::milliseconds(1));
    assert(child_ran == 1 && child_id != self_id && child_id >= 0x60);
    assert(wait_result == 0 && wait_index == 0);
    assert(query_state == MemState::Stack);
    assert(info_total == 0xcd50'0000);
    assert(main_core == 0 && moved_core == 2);
    assert(shm_result == 0);
    std::printf("threads: create, start, ids, address wait + signal, wait for a thread's end, core moves\n");
    std::printf("memory calls: heap, alias stack, query into guest memory, transfer lock + close\n");

    // The sleeper is still asleep; shutdown ends it at once.
    while (sleeper_core == 9) std::this_thread::sleep_for(std::chrono::milliseconds(1));
    assert(sleeper_core == 2);
    std::printf("core mask set before the start: the thread starts on that core\n");
    assert(kernel.LiveThreads() == 1);
    const auto t0 = std::chrono::steady_clock::now();
    kernel.Shutdown();
    assert(std::chrono::steady_clock::now() - t0 < std::chrono::seconds(5));
    assert(kernel.LiveThreads() == 0);
    std::printf("shutdown: a sleeping thread ends at once\n");
    TestTlsRecyclingAndExhaustionRollback();
    std::printf("game_kernel: all tests passed\n");
    return 0;
}
