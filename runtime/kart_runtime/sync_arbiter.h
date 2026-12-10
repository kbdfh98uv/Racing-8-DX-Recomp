// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the console's user-mode synchronisation system calls, natively (docs/NATIVE_ENGINE.md, "native kernel").
//
// The game's locks, condition variables and light events are words in its own memory. Uncontended, the game changes them with
// atomic instructions and never calls the system; only a contended lock, a wait or a wake-up does. This class is what the console
// kernel does for those calls - same rules, same results - with host threads blocking on host condition variables:
//
//   ArbitrateLock / ArbitrateUnlock          LockWait / Unlock        (lock word: owner tag, bit 30 = "has waiters")
//   WaitProcessWideKeyAtomic / SignalPWKey   ConditionWait / ConditionSignal
//   WaitForAddress / SignalToAddress         AddressWait / AddressSignal (less-than, decrement-and-less-than, equal;
//                                                                     signal, increment-if-equal, modify-by-count-if-equal)
//
// Waiters are woken best priority first (lower number = better), first come first served among equals. One lock guards all
// queues, like the kernel's scheduler lock. The words are reached through `Resolve` (guest address -> host pointer, nullptr when
// not mapped) and changed with host atomics, which the game's own exclusive loads/stores see. A thread about to block calls
// `before_block` and, once woken and outside the lock, `after_block` (to give a virtual core up and take it back).
//
// Standard library only: no emulator types (tests: tests/test_sync_arbiter.cpp).
#pragma once

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <list>
#include <map>
#include <mutex>
#include <set>
#include "reservation_journal.h"

namespace KartRuntime {

class SyncArbiter {
public:
    enum class Result { Success, TimedOut, InvalidState, InvalidCurrentMemory, Cancelled };

    static constexpr uint32_t HandleWaitMask = 1u << 30;

    struct Hooks {
        std::function<uint32_t*(uint64_t)> resolve;
        std::function<void()> before_block;
        std::function<void()> after_block;
    };

    explicit SyncArbiter(Hooks hooks_) : hooks{std::move(hooks_)} {}

    // --- mutexes ---------------------------------------------------------------------------------------------------------------

    /// ArbitrateLock: the lock word at `addr` was seen as `owner_tag | HandleWaitMask`. If it still is, wait until the owner
    /// hands the lock over (the word then holds `self_tag`).
    Result LockWait(uint64_t id, uint64_t addr, uint32_t owner_tag, uint32_t self_tag, int priority) {
        Waiter w{id, priority, self_tag};
        {
            std::unique_lock lk{mutex};
            if (cancelled.contains(id)) return Result::Cancelled;
            uint32_t* word = hooks.resolve(addr);
            if (!word) return Result::InvalidCurrentMemory;
            if (Load(word) != (owner_tag | HandleWaitMask)) return Result::Success;
            w.lock_addr = addr;
            Insert(lock_waiters[addr], &w);
            Block(lk, w, -1);
        }
        if (hooks.after_block) hooks.after_block();
        return w.result;
    }

    /// ArbitrateUnlock: hands the lock at `addr` to its best waiter (the word becomes that waiter's tag, with the wait bit if
    /// more wait), or clears it.
    Result Unlock(uint64_t addr) {
        std::unique_lock lk{mutex};
        uint32_t* word = hooks.resolve(addr);
        if (!word) return Result::InvalidCurrentMemory;
        HandOver(addr, word);
        return Result::Success;
    }

    // --- condition variables ---------------------------------------------------------------------------------------------------

    /// WaitProcessWideKeyAtomic: releases the lock at `lock_addr` (as Unlock), marks `cv_key` as waited on, and waits for a
    /// signal; then waits to own the lock again (the word holds `self_tag` on success). `timeout_ns` < 0 waits forever, 0 does
    /// not wait.
    Result ConditionWait(uint64_t id, uint64_t lock_addr, uint64_t cv_key, uint32_t self_tag, int priority, int64_t timeout_ns) {
        Waiter w{id, priority, self_tag};
        {
            std::unique_lock lk{mutex};
            if (cancelled.contains(id)) return Result::Cancelled;
            uint32_t* word = hooks.resolve(lock_addr);
            uint32_t* key = hooks.resolve(cv_key);
            if (!word || !key) return Result::InvalidCurrentMemory;
            // The key first: once the lock is released another thread may take it and signal, and the game only makes the
            // signal call when it sees the key set.
            Store(key, 1);
            std::atomic_thread_fence(std::memory_order_seq_cst);
            HandOver(lock_addr, word, /*release_fence=*/false);
            if (timeout_ns == 0) return Result::TimedOut;
            w.cv_key = cv_key;
            w.lock_addr = lock_addr;
            Insert(cv_waiters[cv_key], &w);
            if (!Block(lk, w, timeout_ns)) {
                RemoveFromQueues(w);
                lk.unlock();
                if (hooks.after_block) hooks.after_block();
                return Result::TimedOut;
            }
        }
        if (hooks.after_block) hooks.after_block();
        return w.result;
    }

    /// SignalProcessWideKey: wakes up to `count` waiters of `cv_key` (all when count <= 0). Each tries to take its lock: free ->
    /// it owns it and runs; held -> it queues on the lock (the wait bit is set). The key word is cleared when nobody is left.
    void ConditionSignal(uint64_t cv_key, int32_t count) {
        std::unique_lock lk{mutex};
        auto it = cv_waiters.find(cv_key);
        int32_t woken = 0;
        while (it != cv_waiters.end() && !it->second.empty() && (count <= 0 || woken < count)) {
            Waiter* w = it->second.front();
            it->second.pop_front();
            w->cv_key = 0;
            ++woken;
            uint32_t* word = hooks.resolve(w->lock_addr);
            if (!word) {
                Wake(*w, Result::InvalidCurrentMemory);
                continue;
            }
            // Take the lock if it is free, else mark it contended and wait for it.
            uint32_t prev = Load(word);
            for (;;) {
                const uint32_t next = prev == 0 ? w->tag : (prev | HandleWaitMask);
                if (CompareExchange(word, prev, next)) break;
            }
            if (prev == 0) {
                Wake(*w, Result::Success);
            } else {
                Insert(lock_waiters[w->lock_addr], w);
            }
        }
        if (it == cv_waiters.end() || it->second.empty()) {
            if (it != cv_waiters.end()) cv_waiters.erase(it);
            if (uint32_t* key = hooks.resolve(cv_key)) Store(key, 0);
        }
    }

    // --- address arbiter -------------------------------------------------------------------------------------------------------

    enum class WaitType { LessThan, DecrementAndLessThan, Equal };
    enum class SignalType { Signal, IncrementIfEqual, ModifyByWaitingCountIfEqual };

    Result AddressWait(uint64_t id, uint64_t addr, WaitType type, int32_t value, int priority, int64_t timeout_ns) {
        Waiter w{id, priority, 0};
        {
            std::unique_lock lk{mutex};
            if (cancelled.contains(id)) return Result::Cancelled;
            uint32_t* word = hooks.resolve(addr);
            if (!word) return Result::InvalidCurrentMemory;
            int32_t current = static_cast<int32_t>(Load(word));
            if (type == WaitType::DecrementAndLessThan) {
                uint32_t expected = static_cast<uint32_t>(current);
                while (static_cast<int32_t>(expected) < value &&
                       !CompareExchange(word, expected, expected - 1)) {
                }
                current = static_cast<int32_t>(expected);
            }
            const bool waits = type == WaitType::Equal ? current == value : current < value;
            if (!waits) return Result::InvalidState;
            if (timeout_ns == 0) return Result::TimedOut;
            w.arb_addr = addr;
            Insert(arb_waiters[addr], &w);
            if (!Block(lk, w, timeout_ns)) {
                RemoveFromQueues(w);
                lk.unlock();
                if (hooks.after_block) hooks.after_block();
                return Result::TimedOut;
            }
        }
        if (hooks.after_block) hooks.after_block();
        return w.result;
    }

    Result AddressSignal(uint64_t addr, SignalType type, int32_t value, int32_t count) {
        std::unique_lock lk{mutex};
        auto it = arb_waiters.find(addr);
        const size_t waiting = it == arb_waiters.end() ? 0 : it->second.size();
        if (type != SignalType::Signal) {
            uint32_t* word = hooks.resolve(addr);
            if (!word) return Result::InvalidCurrentMemory;
            int32_t new_value = value + 1;
            if (type == SignalType::ModifyByWaitingCountIfEqual) {
                // As the kernel: more waiters than will be woken -> value - 1 (count <= 0: all woken -> value - 2), else value;
                // none waiting -> value + 1.
                if (waiting == 0) {
                    new_value = value + 1;
                } else if (count <= 0) {
                    new_value = value - 2;
                } else {
                    // The kernel counts the waiters after the first, stopping once it has seen `count` of them.
                    const size_t others = waiting - 1;
                    new_value = others < static_cast<size_t>(count) ? value - 1 : value;
                }
            }
            uint32_t expected = static_cast<uint32_t>(value);
            if (new_value != value) {
                CompareExchange(word, expected, static_cast<uint32_t>(new_value));
            } else {
                expected = Load(word);
            }
            if (static_cast<int32_t>(expected) != value) return Result::InvalidState;
        }
        int32_t woken = 0;
        while (it != arb_waiters.end() && !it->second.empty() && (count <= 0 || woken < count)) {
            Waiter* w = it->second.front();
            it->second.pop_front();
            w->arb_addr = 0;
            Wake(*w, Result::Success);
            ++woken;
        }
        if (it != arb_waiters.end() && it->second.empty()) arb_waiters.erase(it);
        return Result::Success;
    }

    /// SleepThread with a positive time: the thread sleeps (its core given up) until the time passes or it is terminated.
    Result Sleep(uint64_t id, int64_t ns) {
        Waiter w{id, 0, 0};
        {
            std::unique_lock lk{mutex};
            if (cancelled.contains(id)) return Result::Cancelled;
            Insert(sleepers[id], &w);
            const bool woken = Block(lk, w, ns);
            if (!woken) RemoveFromQueues(w);
        }
        if (hooks.after_block) hooks.after_block();
        return w.done ? w.result : Result::Success;
    }

    /// Thread `id` is being terminated: its current wait (if any) and every later one ends at once with Cancelled, as the
    /// kernel ends a terminating thread's waits. Ids are never reused.
    void Cancel(uint64_t id) {
        std::unique_lock lk{mutex};
        cancelled.insert(id);
        for (auto* m : {&lock_waiters, &cv_waiters, &arb_waiters, &sleepers}) {
            for (auto& [key, q] : *m) {
                for (Waiter* w : q) {
                    if (w->id != id) continue;
                    Waiter* found = w;
                    RemoveFromQueues(*found);
                    Wake(*found, Result::Cancelled);
                    return;
                }
            }
        }
    }

    /// Waiters currently queued (tests and diagnostics).
    size_t Waiting() {
        std::scoped_lock lk{mutex};
        size_t n = 0;
        for (auto* m : {&lock_waiters, &cv_waiters, &arb_waiters})
            for (auto& [k, q] : *m) n += q.size();
        return n;
    }

private:
    struct Waiter {
        uint64_t id;
        int priority;
        uint32_t tag;
        uint64_t lock_addr = 0; ///< queued on this lock (lock_waiters) when cv_key == 0
        uint64_t cv_key = 0;    ///< queued on this condition variable
        uint64_t arb_addr = 0;  ///< queued on this address (arbiter)
        bool done = false;
        Result result = Result::Success;
        std::condition_variable cv;
        Waiter(uint64_t i, int p, uint32_t t) : id{i}, priority{p}, tag{t} {}
    };
    using Queue = std::list<Waiter*>;

    // std::atomic_ref (not the GCC __atomic builtins, which MSVC lacks): the words are 4-byte aligned guest memory.
    static uint32_t Load(uint32_t* p) { return std::atomic_ref<uint32_t>(*p).load(std::memory_order_seq_cst); }
    static void Store(uint32_t* p, uint32_t v) {
        auto journal=ReservationJournal::Process().Acquire();
        std::atomic_ref<uint32_t>(*p).store(v, std::memory_order_seq_cst);
        journal.RecordWrite(p,sizeof(*p));
    }
    static bool CompareExchange(uint32_t* p, uint32_t& expected, uint32_t desired) {
        auto journal=ReservationJournal::Process().Acquire();
        const bool stored=std::atomic_ref<uint32_t>(*p).compare_exchange_strong(expected, desired, std::memory_order_seq_cst);
        if(stored)journal.RecordWrite(p,sizeof(*p));
        return stored;
    }

    static void Insert(Queue& q, Waiter* w) {
        auto it = q.begin();
        while (it != q.end() && (*it)->priority <= w->priority) ++it;
        q.insert(it, w);
    }

    void Wake(Waiter& w, Result r) {
        w.result = r;
        w.done = true;
        w.cv.notify_one();
    }

    /// The lock at `addr` passes to its best waiter, or becomes free. Lock held.
    void HandOver(uint64_t addr, uint32_t* word, bool release_fence = true) {
        uint32_t next = 0;
        auto it = lock_waiters.find(addr);
        if (it != lock_waiters.end() && !it->second.empty()) {
            Waiter* w = it->second.front();
            it->second.pop_front();
            next = w->tag | (it->second.empty() ? 0 : HandleWaitMask);
            if (it->second.empty()) lock_waiters.erase(it);
            w->lock_addr = 0;
            if (release_fence) std::atomic_thread_fence(std::memory_order_seq_cst);
            Store(word, next);
            Wake(*w, Result::Success);
            return;
        }
        if (release_fence) std::atomic_thread_fence(std::memory_order_seq_cst);
        Store(word, next);
    }

    /// Blocks until woken (true) or the timeout passes (false, still queued). `lk` is held on return.
    bool Block(std::unique_lock<std::mutex>& lk, Waiter& w, int64_t timeout_ns) {
        if (hooks.before_block) {
            lk.unlock();
            hooks.before_block();
            lk.lock();
        }
        if (timeout_ns < 0) {
            w.cv.wait(lk, [&] { return w.done; });
            return true;
        }
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::nanoseconds(timeout_ns);
        return w.cv.wait_until(lk, deadline, [&] { return w.done; });
    }

    void RemoveFromQueues(Waiter& w) {
        auto drop = [&](std::map<uint64_t, Queue>& m, uint64_t key) {
            if (auto it = m.find(key); it != m.end()) {
                it->second.remove(&w);
                if (it->second.empty()) m.erase(it);
            }
        };
        if (w.cv_key) {
            drop(cv_waiters, w.cv_key);
            w.cv_key = 0;
        } else if (w.lock_addr) {
            drop(lock_waiters, w.lock_addr);
        }
        if (w.arb_addr) drop(arb_waiters, w.arb_addr);
        drop(sleepers, w.id);
        w.lock_addr = 0;
        w.arb_addr = 0;
    }

    Hooks hooks;
    std::mutex mutex;
    std::map<uint64_t, Queue> lock_waiters, cv_waiters, arb_waiters, sleepers; ///< sleepers by thread id
    std::set<uint64_t> cancelled;
};

} // namespace KartRuntime
