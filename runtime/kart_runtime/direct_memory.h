// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime: direct game memory.
//
// The game's address space is one reserved host range ("arena"): game address A lives at arena + A. Recompiled code built for
// direct memory reads and writes there with plain host instructions, with no lookup and no call. That only works for pages that
// are mapped with the right access, so this file supplies what the lookup path used to do for the rest, from a fault handler:
//
//   read of an unmapped page    reads zeros (a zero page is mapped there, read-only): what the lookup path returned. A character
//                               mod that leaves a null object pointer in the game does this every frame; after the first fault
//                               the page is there and later reads cost nothing.
//   write to an unmapped page   is dropped: the page is made writable for that one instruction (single step), then replaced with
//                               a zero page again. Two signals per write is far too slow for code that fills a whole buffer it
//                               never got (a game without firmware decodes Mii data into a null buffer, 300,000 writes a
//                               second), so a page that takes kSinkAfter such writes becomes a "sink": it stays writable, and
//                               ZeroSinks(), which the caller runs once per frame, empties all sinks. Writes to a sink are
//                               gone by the next frame instead of at once.
//   access to a mapped page the game has no permission for (the lookup path ignored permissions): the page is opened for good.
//
// Faults outside the arena are not ours and go to the previous handler. Everything is counted (Stats) so a caller can log it.
// Linux x86-64 (signals) and Windows x64 (a vectored exception handler; the arena places its pages, see ArenaOps). Install
// returns false elsewhere and the caller must not load direct-memory game code then.
// No dependencies beyond the standard library and the OS; see README.md.
#pragma once

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstdlib>
#include <limits>

#if defined(__linux__) && defined(__x86_64__)
#include <signal.h>
#include <sys/mman.h>
#include <ucontext.h>
#elif defined(_WIN32) && (defined(_M_X64) || defined(__x86_64__))
#include <cstdio>
#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#endif

namespace KartRuntime::DirectMemory {

/// True when the game has this address mapped. Called from the fault handler: it may only read memory (no locks, no allocation).
/// On Windows it is never called under the handler's own locks, so it may fault (a page table committed on first touch).
using IsMappedFn = bool (*)(std::uint64_t game_address);

/// What the arena holds at a game page: nothing, the game's memory, or a page this handler placed.
enum class PageKind { Free, Game, Handler };

/// Windows: the arena places the handler's pages (common/host_memory.cpp, HostMemory::HandlerOps). They are views the arena
/// tracks like the game's own, so a game Map over them removes them, as mmap(MAP_FIXED) does on Linux. Game addresses, paged.
struct ArenaOps {
    void* ctx;
    PageKind (*classify)(void* ctx, std::uint64_t game_page);
    bool (*map_zero)(void* ctx, std::uint64_t game_page);                    ///< 4 KiB view of the shared zero page, read-only
    bool (*map_scratch)(void* ctx, std::uint64_t game_page);                 ///< 4 KiB view of the scratch page, read-write
    bool (*map_sinks)(void* ctx, std::uint64_t start, std::uint64_t length); ///< one view of the sink reservoir; false when full
    bool (*open_game_page)(void* ctx, std::uint64_t game_page);              ///< makes a page of a game view read-write
    void (*zero_sinks)(void* ctx);                                           ///< zeroes the reservoir handed out so far
};

struct Stats {
    std::atomic<std::uint64_t> unmapped_reads{0};  ///< faults: reads of unmapped pages (each page faults once)
    std::atomic<std::uint64_t> unmapped_writes{0}; ///< faults: dropped writes to unmapped pages
    std::atomic<std::uint64_t> opened_pages{0};    ///< mapped pages opened because the game lacked permission
    std::atomic<std::uint64_t> last_unmapped{0};   ///< game address of the latest unmapped access
    std::atomic<std::uint64_t> last_opened{0};     ///< game address of the latest opened page
    std::atomic<std::uint64_t> sink_pages{0};      ///< unmapped pages that take writes without a fault (emptied by ZeroSinks)
    std::atomic<std::uint64_t> last_write_ip{0};   ///< host instruction address of the latest dropped write (which code did it)
    std::atomic<std::uint64_t> retry_giveups{0};   ///< Windows: accesses retried too long, passed on to the next handler
    std::atomic<std::uint64_t> last_giveup{0};     ///< game address of the latest of those
};

inline Stats& GetStats() {
    static Stats stats;
    return stats;
}

namespace Detail {
inline std::atomic<std::uint8_t*> g_base{nullptr};
inline std::atomic<std::uint64_t> g_size{0};
inline std::atomic<IsMappedFn> g_is_mapped{nullptr};
inline constexpr std::uint32_t kSinkAfter = 16;   ///< dropped writes to one page before it becomes a sink
inline constexpr std::size_t kCountSlots = 4096;  ///< write counters, a direct-mapped cache keyed by page
inline constexpr std::size_t kMaxRanges = 1024;   ///< separate sink ranges; past that, writes are single-stepped again
inline constexpr std::uint64_t kMaxGrow = 1u << 20; ///< a range that keeps being extended grows by up to this much at once
inline std::atomic<std::uint64_t> g_count_page[kCountSlots];
inline std::atomic<std::uint32_t> g_count[kCountSlots];
/// Sink ranges [start, end) in game addresses. Code that fills a buffer it never got walks upwards through memory, so a sink is
/// usually the page after an existing range: ranges keep the list short and let the range grow ahead of the writer.
struct SinkRange {
    std::uint64_t start, end;
};
inline SinkRange g_ranges[kMaxRanges];
inline std::size_t g_range_count = 0;
inline std::atomic_flag g_range_lock = ATOMIC_FLAG_INIT; ///< spin lock: taken in the fault handler and in ZeroSinks
struct RangeLock {
    RangeLock() {
        while (g_range_lock.test_and_set(std::memory_order_acquire)) {
        }
    }
    ~RangeLock() { g_range_lock.clear(std::memory_order_release); }
};

/// Counts a dropped write to `page` (a game address); true when the page should become a sink now.
inline bool CountWrite(std::uint64_t page) {
    const std::size_t slot = (page >> 12) % kCountSlots;
    if (g_count_page[slot].load(std::memory_order_relaxed) != page + 1) {
        g_count_page[slot].store(page + 1, std::memory_order_relaxed);
        g_count[slot].store(1, std::memory_order_relaxed);
        return false;
    }
    return g_count[slot].fetch_add(1, std::memory_order_relaxed) + 1 >= kSinkAfter;
}
#if defined(__linux__) && defined(__x86_64__)
inline struct sigaction g_old_segv {};
inline struct sigaction g_old_trap {};
/// Pages made writable for the instruction being stepped (one instruction can touch two pages).
inline thread_local void* t_stepping[2] = {nullptr, nullptr};

inline void Chain(const struct sigaction& old, int sig, siginfo_t* info, void* raw) {
    if (old.sa_flags & SA_SIGINFO) {
        if (old.sa_sigaction) return old.sa_sigaction(sig, info, raw);
    } else if (old.sa_handler != SIG_DFL && old.sa_handler != SIG_IGN) {
        return old.sa_handler(sig);
    }
    // No earlier handler: die the default way, with the fault reported as itself.
    struct sigaction dfl {};
    dfl.sa_handler = SIG_DFL;
    sigaction(sig, &dfl, nullptr);
}

inline void OnSegv(int sig, siginfo_t* info, void* raw) {
    auto* uc = static_cast<ucontext_t*>(raw);
    std::uint8_t* const base = g_base.load(std::memory_order_acquire);
    auto* const fault = static_cast<std::uint8_t*>(info->si_addr);
    if (!base || fault < base || fault >= base + g_size.load(std::memory_order_relaxed)) return Chain(g_old_segv, sig, info, raw);
    const std::uint64_t game = static_cast<std::uint64_t>(fault - base);
    void* const page = base + (game & ~std::uint64_t{0xfff});
    const bool write = (uc->uc_mcontext.gregs[REG_ERR] & 2) != 0;
    Stats& stats = GetStats();
    const IsMappedFn is_mapped = g_is_mapped.load(std::memory_order_relaxed);
    if (is_mapped && is_mapped(game)) {
        if (mprotect(page, 0x1000, PROT_READ | PROT_WRITE) != 0) return Chain(g_old_segv, sig, info, raw);
        stats.opened_pages.fetch_add(1, std::memory_order_relaxed);
        stats.last_opened.store(game, std::memory_order_relaxed);
        return;
    }
    stats.last_unmapped.store(game, std::memory_order_relaxed);
    if (!write) {
        if (mmap(page, 0x1000, PROT_READ, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0) == MAP_FAILED) {
            return Chain(g_old_segv, sig, info, raw);
        }
        stats.unmapped_reads.fetch_add(1, std::memory_order_relaxed);
        return;
    }
    stats.last_write_ip.store(static_cast<std::uint64_t>(uc->uc_mcontext.gregs[REG_RIP]), std::memory_order_relaxed);
    const std::uint64_t game_page = game & ~std::uint64_t{0xfff};
    if (CountWrite(game_page)) {
        RangeLock lock;
        // The page right after a range extends it, and by as much as the range has already grown (up to kMaxGrow, stopping at
        // anything the game has mapped): a writer walking through memory soon stops faulting at all.
        std::uint64_t start = game_page, end = game_page + 0x1000;
        SinkRange* into = nullptr;
        for (std::size_t i = 0; i < g_range_count; ++i) {
            if (g_ranges[i].end == game_page) {
                into = &g_ranges[i];
                const std::uint64_t want = std::min(g_ranges[i].end - g_ranges[i].start, kMaxGrow);
                const std::uint64_t limit = g_size.load(std::memory_order_relaxed);
                while (end - start < want && end < limit && !(is_mapped && is_mapped(end))) end += 0x1000;
                break;
            }
        }
        if ((into || g_range_count < kMaxRanges) &&
            mmap(base + start, end - start, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0) != MAP_FAILED) {
            if (into) into->end = end;
            else g_ranges[g_range_count++] = {start, end};
            stats.sink_pages.fetch_add((end - start) >> 12, std::memory_order_relaxed);
            stats.unmapped_writes.fetch_add(1, std::memory_order_relaxed);
            return; // the write happens, into the sink
        }
    }
    int slot = t_stepping[0] == nullptr ? 0 : (t_stepping[1] == nullptr ? 1 : -1);
    if (slot < 0 || mmap(page, 0x1000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0) == MAP_FAILED) {
        return Chain(g_old_segv, sig, info, raw);
    }
    t_stepping[slot] = page;
    uc->uc_mcontext.gregs[REG_EFL] |= 0x100; // trap flag: SIGTRAP after this instruction
    stats.unmapped_writes.fetch_add(1, std::memory_order_relaxed);
}

inline void OnTrap(int sig, siginfo_t* info, void* raw) {
    if (!t_stepping[0]) return Chain(g_old_trap, sig, info, raw);
    auto* uc = static_cast<ucontext_t*>(raw);
    for (void*& page : t_stepping) {
        if (page) mmap(page, 0x1000, PROT_READ, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0); // a fresh zero page: the write is gone
        page = nullptr;
    }
    uc->uc_mcontext.gregs[REG_EFL] &= ~static_cast<greg_t>(0x100);
}
#elif defined(_WIN32) && (defined(_M_X64) || defined(__x86_64__))
inline ArenaOps g_ops{}; ///< a copy: HostMemory::HandlerOps returns them by value
inline void* g_veh = nullptr;
/// Pages made writable for the instruction being stepped (host addresses; one instruction can touch two pages).
inline thread_local std::uint8_t* t_stepping[2] = {nullptr, nullptr};
/// An access that keeps being retried (a Map that never places its view) is given up after this long: a crash, not a hang.
inline constexpr std::uint64_t kRetryLimitMs = 5000;
inline std::uint64_t g_retry_limit_ms = kRetryLimitMs; // tests shorten it
inline thread_local std::uint64_t t_retry_address = 0, t_retry_first = 0, t_retry_last = 0;

/// Any fault the handler resolves ends the retry window: only an unbroken run of retries may add up to the limit.
inline void EndRetries() { t_retry_first = 0; }

/// True when the access to `game` may be retried once more. A retry that works never comes back here, so the window starts
/// again after a pause (another access since) as well as on another address.
inline bool KeepRetrying(std::uint64_t game) {
    const std::uint64_t now = GetTickCount64();
    if (game != t_retry_address || t_retry_first == 0 || now - t_retry_last > g_retry_limit_ms / 2) {
        t_retry_address = game;
        t_retry_first = now;
    } else if (now - t_retry_first >= g_retry_limit_ms) {
        t_retry_first = 0;
        GetStats().retry_giveups.fetch_add(1, std::memory_order_relaxed);
        GetStats().last_giveup.store(game, std::memory_order_relaxed);
        std::fprintf(stderr, "kart_runtime: direct memory: gave up retrying an access to game address 0x%llx\n",
                     static_cast<unsigned long long>(game));
        return false;
    }
    t_retry_last = now;
    return true;
}

/// Makes `game_page` a sink, extending a range as on Linux (see OnSegv). The range lock only guards the table: is_mapped (the
/// page table may fault on first touch) and the arena ops run outside it. False when it cannot: the write is stepped then.
inline bool MakeSink(std::uint64_t game_page, IsMappedFn is_mapped) {
    std::uint64_t want = 0; // stays 0 when no range ends here
    {
        RangeLock lock;
        for (std::size_t i = 0; i < g_range_count; ++i) {
            if (g_ranges[i].end == game_page) {
                want = (std::min)(g_ranges[i].end - g_ranges[i].start, kMaxGrow);
                break;
            }
        }
        if (want == 0 && g_range_count >= kMaxRanges) return false;
    }
    const std::uint64_t limit = g_size.load(std::memory_order_relaxed);
    std::uint64_t end = game_page + 0x1000;
    while (end - game_page < want && end < limit && !(is_mapped && is_mapped(end))) end += 0x1000;
    if (!g_ops.map_sinks(g_ops.ctx, game_page, end - game_page)) {
        // A game view in the way or a reservoir short of the whole run: the faulting page alone.
        if (end == game_page + 0x1000) return false;
        end = game_page + 0x1000;
        if (!g_ops.map_sinks(g_ops.ctx, game_page, 0x1000)) return false;
    }
    {
        RangeLock lock;
        std::size_t i = 0;
        while (i < g_range_count && g_ranges[i].end != game_page) ++i;
        if (i < g_range_count) g_ranges[i].end = end;
        else if (g_range_count < kMaxRanges) g_ranges[g_range_count++] = {game_page, end};
    }
    GetStats().sink_pages.fetch_add((end - game_page) >> 12, std::memory_order_relaxed);
    return true;
}

/// OnSegv and OnTrap in one. The arena's tracking decides, not the page table alone: each op takes the arena's lock, and one
/// that fails because a game Map or Unmap came in between sends the decision round again.
inline LONG CALLBACK OnException(EXCEPTION_POINTERS* info) {
    const EXCEPTION_RECORD& rec = *info->ExceptionRecord;
    CONTEXT& context = *info->ContextRecord;
    if (rec.ExceptionCode == EXCEPTION_SINGLE_STEP) {
        if (!t_stepping[0]) return EXCEPTION_CONTINUE_SEARCH;
        std::uint8_t* const base = g_base.load(std::memory_order_acquire);
        for (std::uint8_t*& page : t_stepping) {
            // A zero page again: the write is gone. Fails only if the game mapped the page meanwhile: nothing to undo then.
            if (page) g_ops.map_zero(g_ops.ctx, static_cast<std::uint64_t>(page - base));
            page = nullptr;
        }
        context.EFlags &= ~DWORD{0x100};
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    if (rec.ExceptionCode != EXCEPTION_ACCESS_VIOLATION || rec.NumberParameters < 2) return EXCEPTION_CONTINUE_SEARCH;
    std::uint8_t* const base = g_base.load(std::memory_order_acquire);
    auto* const fault = reinterpret_cast<std::uint8_t*>(rec.ExceptionInformation[1]);
    // Before any lock or call: other faults, a nested one on the page table among them, belong to other handlers.
    if (!base || fault < base || fault >= base + g_size.load(std::memory_order_relaxed)) return EXCEPTION_CONTINUE_SEARCH;
    if (rec.ExceptionInformation[0] > 1) return EXCEPTION_CONTINUE_SEARCH; // 0 read, 1 write, 8 execute
    const bool write = rec.ExceptionInformation[0] == 1;
    const std::uint64_t game = static_cast<std::uint64_t>(fault - base);
    const std::uint64_t game_page = game & ~std::uint64_t{0xfff};
    const IsMappedFn is_mapped = g_is_mapped.load(std::memory_order_relaxed);
    Stats& stats = GetStats();
    for (int round = 0; round < 4; ++round) { // rounds without progress: the arena itself fails, chain
        const PageKind kind = g_ops.classify(g_ops.ctx, game_page);
        if (kind == PageKind::Game) {
            // Permitted already (a Map finished while this fault waited): run it again as it is, without opening the page.
            MEMORY_BASIC_INFORMATION page_info{};
            if (VirtualQuery(base + game_page, &page_info, sizeof(page_info)) && page_info.State == MEM_COMMIT) {
                const DWORD p = page_info.Protect & 0xff; // without PAGE_GUARD and the cache modifiers
                const bool permitted = write ? (p == PAGE_READWRITE || p == PAGE_WRITECOPY || p == PAGE_EXECUTE_READWRITE ||
                                                p == PAGE_EXECUTE_WRITECOPY)
                                             : p != PAGE_NOACCESS;
                if (permitted) {
                    EndRetries();
                    return EXCEPTION_CONTINUE_EXECUTION;
                }
            }
            if (!g_ops.open_game_page(g_ops.ctx, game_page)) continue; // the view went away meanwhile
            stats.opened_pages.fetch_add(1, std::memory_order_relaxed);
            stats.last_opened.store(game, std::memory_order_relaxed);
            EndRetries();
            return EXCEPTION_CONTINUE_EXECUTION;
        }
        if (is_mapped && is_mapped(game)) {
            if (!KeepRetrying(game)) return EXCEPTION_CONTINUE_SEARCH;
            SwitchToThread(); // a game Map is placing its view: run the instruction again once it has
            return EXCEPTION_CONTINUE_EXECUTION;
        }
        if (!write) {
            if (kind == PageKind::Handler) { // all readable: one was being replaced
                return KeepRetrying(game) ? EXCEPTION_CONTINUE_EXECUTION : EXCEPTION_CONTINUE_SEARCH;
            }
            if (!g_ops.map_zero(g_ops.ctx, game_page)) continue;
            stats.last_unmapped.store(game, std::memory_order_relaxed);
            stats.unmapped_reads.fetch_add(1, std::memory_order_relaxed);
            EndRetries();
            return EXCEPTION_CONTINUE_EXECUTION;
        }
        stats.last_unmapped.store(game, std::memory_order_relaxed);
        stats.last_write_ip.store(context.Rip, std::memory_order_relaxed);
        if (CountWrite(game_page) && MakeSink(game_page, is_mapped)) {
            stats.unmapped_writes.fetch_add(1, std::memory_order_relaxed);
            EndRetries();
            return EXCEPTION_CONTINUE_EXECUTION; // the write happens, into the sink
        }
        // The same page again (another thread's step put the zero page back first) keeps its slot.
        std::uint8_t* const page = base + game_page;
        const int slot = (!t_stepping[0] || t_stepping[0] == page) ? 0 : (!t_stepping[1] || t_stepping[1] == page) ? 1 : -1;
        if (slot < 0) return EXCEPTION_CONTINUE_SEARCH;
        if (!g_ops.map_scratch(g_ops.ctx, game_page)) continue;
        t_stepping[slot] = page;
        context.EFlags |= 0x100; // trap flag: EXCEPTION_SINGLE_STEP after this instruction
        stats.unmapped_writes.fetch_add(1, std::memory_order_relaxed);
        EndRetries();
        return EXCEPTION_CONTINUE_EXECUTION;
    }
    return EXCEPTION_CONTINUE_SEARCH;
}
#endif
} // namespace Detail

/// Empties the sink pages (see the top of the file): call once per frame, from any one thread. Sinks the game has mapped real
/// memory over since are left alone.
inline void ZeroSinks() {
#if defined(__linux__) && defined(__x86_64__)
    std::uint8_t* const base = Detail::g_base.load(std::memory_order_relaxed);
    if (!base) return;
    const IsMappedFn is_mapped = Detail::g_is_mapped.load(std::memory_order_relaxed);
    Detail::RangeLock lock;
    for (std::size_t i = 0; i < Detail::g_range_count; ++i) {
        const Detail::SinkRange range = Detail::g_ranges[i];
        // Pages the game has mapped since are its own now: empty only the runs between them.
        std::uint64_t run = range.start;
        for (std::uint64_t page = range.start; page <= range.end; page += 0x1000) {
            if (page == range.end || (is_mapped && is_mapped(page))) {
                if (page > run) madvise(base + run, page - run, MADV_DONTNEED);
                run = page + 0x1000;
            }
        }
    }
#elif defined(_WIN32) && (defined(_M_X64) || defined(__x86_64__))
    // The reservoir behind the sinks, through the backing view (a sink the game mapped over is no longer shown anywhere).
    if (Detail::g_base.load(std::memory_order_relaxed)) Detail::g_ops.zero_sinks(Detail::g_ops.ctx);
#endif
}

/// Starts handling faults in [base, base + size). The caller serializes installation
/// before starting guest threads. Publish the arena only after the OS handler(s) succeed.
inline bool Install(std::uint8_t* base, std::uint64_t size, IsMappedFn is_mapped, const ArenaOps* ops = nullptr) {
    const auto address = reinterpret_cast<std::uintptr_t>(base);
    if (!base || !size || (address & 0xfff) || (size & 0xfff) ||
        size > std::numeric_limits<std::uintptr_t>::max() - address) return false;
    const auto existing = Detail::g_base.load(std::memory_order_acquire);
    const bool same = existing == base && Detail::g_size.load() == size &&
                      Detail::g_is_mapped.load() == is_mapped;
#if defined(__linux__) && defined(__x86_64__)
    (void)ops;
    if (existing) return same;
    struct sigaction sa {};
    sa.sa_flags = SA_SIGINFO | SA_NODEFER | SA_ONSTACK;
    sigemptyset(&sa.sa_mask);
    sa.sa_sigaction = &Detail::OnSegv;
    if (sigaction(SIGSEGV, &sa, &Detail::g_old_segv) != 0) return false;
    sa.sa_sigaction = &Detail::OnTrap;
    if (sigaction(SIGTRAP, &sa, &Detail::g_old_trap) != 0) {
        // Do not leave a partially installed handler or advertise an arena.
        if (sigaction(SIGSEGV, &Detail::g_old_segv, nullptr) != 0) std::abort();
        return false;
    }
    Detail::g_is_mapped.store(is_mapped, std::memory_order_relaxed);
    Detail::g_size.store(size, std::memory_order_relaxed);
    Detail::g_base.store(base, std::memory_order_release);
    return true;
#elif defined(_WIN32) && (defined(_M_X64) || defined(__x86_64__))
    // Windows needs the arena's ops (HostMemory::HandlerOps; all null without a fastmem arena).
    if (!ops || !ops->classify || !ops->map_zero || !ops->map_scratch || !ops->map_sinks || !ops->open_game_page ||
        !ops->zero_sinks) {
        return false;
    }
    if (existing) {
        const auto& old = Detail::g_ops;
        return same && old.ctx == ops->ctx && old.classify == ops->classify &&
               old.map_zero == ops->map_zero && old.map_scratch == ops->map_scratch &&
               old.map_sinks == ops->map_sinks && old.open_game_page == ops->open_game_page &&
               old.zero_sinks == ops->zero_sinks;
    }
    Detail::g_veh = AddVectoredExceptionHandler(1, &Detail::OnException);
    if (!Detail::g_veh) return false;
    Detail::g_ops = *ops;
    Detail::g_is_mapped.store(is_mapped, std::memory_order_relaxed);
    Detail::g_size.store(size, std::memory_order_relaxed);
    Detail::g_base.store(base, std::memory_order_release);
    return true;
#else
    (void)same, (void)ops;
    return false;
#endif
}

#if defined(_WIN32) && (defined(_M_X64) || defined(__x86_64__))
/// Tests only: removes the handler and forgets everything (counters and Stats too), so a test can Install on a new arena.
inline void Uninstall() {
    if (Detail::g_veh) RemoveVectoredExceptionHandler(Detail::g_veh);
    Detail::g_veh = nullptr;
    Detail::g_base.store(nullptr);
    Detail::g_size.store(0);
    Detail::g_is_mapped.store(nullptr);
    Detail::g_ops = {};
    for (std::size_t i = 0; i < Detail::kCountSlots; ++i) {
        Detail::g_count_page[i].store(0);
        Detail::g_count[i].store(0);
    }
    Detail::g_range_count = 0;
    Detail::t_stepping[0] = Detail::t_stepping[1] = nullptr;
    Detail::g_retry_limit_ms = Detail::kRetryLimitMs;
    Detail::t_retry_first = 0;
    Stats& stats = GetStats();
    for (auto* counter : {&stats.unmapped_reads, &stats.unmapped_writes, &stats.opened_pages, &stats.last_unmapped,
                          &stats.last_opened, &stats.sink_pages, &stats.last_write_ip, &stats.retry_giveups,
                          &stats.last_giveup}) {
        counter->store(0);
    }
}
#endif

} // namespace KartRuntime::DirectMemory
