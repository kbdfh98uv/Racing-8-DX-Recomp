// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/sync_arbiter.h: the console's lock / condition variable / address-wait protocol (as the SDK's user-mode
// side drives it) on many host threads.
#include "../sync_arbiter.h"

#include <cassert>
#include <cstdio>
#include <thread>
#include <vector>

using KartRuntime::SyncArbiter;

namespace {

uint32_t memory[64];
std::atomic<int> blocks{0}, unblocks{0};

SyncArbiter MakeArbiter() {
    return SyncArbiter{{
        [](uint64_t a) -> uint32_t* { return a >= 0x1000 && a < 0x1000 + sizeof(memory) ? &memory[(a - 0x1000) / 4] : nullptr; },
        [] { blocks++; },
        [] { unblocks++; },
    }};
}

uint32_t* Word(uint64_t a) { return &memory[(a - 0x1000) / 4]; }

// The SDK's mutex (nn::os::SdkMutex / InternalCriticalSection): fast path in user mode, system calls when contended.
void Lock(SyncArbiter& arb, uint64_t addr, uint32_t tag, int prio) {
    uint32_t* w = Word(addr);
    for (;;) {
        uint32_t cur = 0;
        if (__atomic_compare_exchange_n(w, &cur, tag, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) return;
        if ((cur & ~SyncArbiter::HandleWaitMask) == tag) return; // owned (handed over)
        const uint32_t marked = cur | SyncArbiter::HandleWaitMask;
        if (cur != marked && !__atomic_compare_exchange_n(w, &cur, marked, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED)) continue;
        arb.LockWait(tag, addr, marked & ~SyncArbiter::HandleWaitMask, tag, prio);
        if ((__atomic_load_n(w, __ATOMIC_ACQUIRE) & ~SyncArbiter::HandleWaitMask) == tag) return;
    }
}

void Unlock(SyncArbiter& arb, uint64_t addr, uint32_t tag) {
    uint32_t* w = Word(addr);
    uint32_t cur = tag;
    if (__atomic_compare_exchange_n(w, &cur, 0, false, __ATOMIC_RELEASE, __ATOMIC_RELAXED)) return;
    arb.Unlock(addr);
}

void TestMutex() {
    auto arb = MakeArbiter();
    constexpr uint64_t lock = 0x1000;
    long counter = 0;
    std::vector<std::thread> ts;
    for (int t = 0; t < 12; ++t) {
        ts.emplace_back([&, t] {
            const uint32_t tag = 0x100 + t;
            for (int i = 0; i < 20000; ++i) {
                Lock(arb, lock, tag, 44 + (t % 3));
                const long c = counter;
                if ((i & 63) == 0) std::this_thread::yield();
                counter = c + 1;
                Unlock(arb, lock, tag);
            }
        });
    }
    for (auto& t : ts) t.join();
    assert(counter == 12 * 20000);
    assert(*Word(lock) == 0);
    assert(arb.Waiting() == 0);
    std::printf("mutex: %ld increments, %d blocking waits\n", counter, blocks.load());
}

void TestConditionVariable() {
    auto arb = MakeArbiter();
    constexpr uint64_t lock = 0x1010, key = 0x1014;
    int queue = 0, produced = 0, consumed = 0;
    constexpr int kItems = 20000;
    std::vector<std::thread> ts;
    for (int c = 0; c < 4; ++c) {
        ts.emplace_back([&, c] {
            const uint32_t tag = 0x200 + c;
            for (;;) {
                Lock(arb, lock, tag, 44);
                while (queue == 0 && consumed < kItems) {
                    arb.ConditionWait(tag, lock, key, tag, 44, -1);
                    Lock(arb, lock, tag, 44); // owned already when woken with the lock; else take it
                }
                if (consumed >= kItems) {
                    Unlock(arb, lock, tag);
                    arb.ConditionSignal(key, -1);
                    return;
                }
                --queue;
                __atomic_store_n(&consumed, consumed + 1, __ATOMIC_RELEASE);
                Unlock(arb, lock, tag);
            }
        });
    }
    for (int p = 0; p < 2; ++p) {
        ts.emplace_back([&, p] {
            const uint32_t tag = 0x300 + p;
            for (;;) {
                Lock(arb, lock, tag, 44);
                if (produced >= kItems) {
                    Unlock(arb, lock, tag);
                    return;
                }
                ++queue;
                ++produced;
                const bool signal = __atomic_load_n(Word(key), __ATOMIC_ACQUIRE) != 0;
                Unlock(arb, lock, tag);
                if (signal) arb.ConditionSignal(key, 1);
            }
        });
    }
    // Wake everyone at the end.
    for (int i = 0; i < 200 && __atomic_load_n(&consumed, __ATOMIC_ACQUIRE) < kItems; ++i) std::this_thread::sleep_for(std::chrono::milliseconds(10));
    arb.ConditionSignal(key, -1);
    for (auto& t : ts) t.join();
    assert(consumed == kItems && produced == kItems && queue == 0);
    assert(arb.Waiting() == 0);
    std::printf("condition variable: %d items through 2 producers / 4 consumers\n", consumed);

    // Timeout: nobody signals.
    const auto t0 = std::chrono::steady_clock::now();
    Lock(arb, lock, 0x400, 44);
    const auto r = arb.ConditionWait(0x400, lock, key, 0x400, 44, 20'000'000);
    assert(r == SyncArbiter::Result::TimedOut);
    assert(std::chrono::steady_clock::now() - t0 >= std::chrono::milliseconds(19));
    assert(*Word(lock) == 0); // released by the wait
    assert(arb.Waiting() == 0);
    assert(arb.ConditionWait(0x400, lock, key, 0x400, 44, 0) == SyncArbiter::Result::TimedOut);
}

void TestPriorityOrder() {
    auto arb = MakeArbiter();
    constexpr uint64_t addr = 0x1020;
    *Word(addr) = 0;
    std::vector<int> order;
    std::mutex order_lock;
    std::vector<std::thread> ts;
    const int prios[] = {50, 30, 40, 30, 20};
    for (int i = 0; i < 5; ++i) {
        ts.emplace_back([&, i] {
            assert(arb.AddressWait(7, addr, SyncArbiter::WaitType::Equal, 0, prios[i], -1) == SyncArbiter::Result::Success);
            std::scoped_lock lk{order_lock};
            order.push_back(prios[i]);
        });
        while (arb.Waiting() < static_cast<size_t>(i + 1)) std::this_thread::yield();
    }
    for (int i = 0; i < 5; ++i) {
        arb.AddressSignal(addr, SyncArbiter::SignalType::Signal, 0, 1);
        while (true) {
            std::scoped_lock lk{order_lock};
            if (order.size() == static_cast<size_t>(i + 1)) break;
        }
    }
    for (auto& t : ts) t.join();
    const std::vector<int> expect{20, 30, 30, 40, 50};
    assert(order == expect);
    std::printf("address arbiter: woken best priority first\n");
}

void TestArbiterRules() {
    auto arb = MakeArbiter();
    constexpr uint64_t a = 0x1030;
    using R = SyncArbiter::Result;
    *Word(a) = 5;
    assert(arb.AddressWait(7, a, SyncArbiter::WaitType::Equal, 4, 44, -1) == R::InvalidState);
    assert(arb.AddressWait(7, a, SyncArbiter::WaitType::LessThan, 5, 44, -1) == R::InvalidState);
    assert(arb.AddressWait(7, a, SyncArbiter::WaitType::LessThan, 6, 44, 0) == R::TimedOut);
    assert(arb.AddressWait(7, a, SyncArbiter::WaitType::DecrementAndLessThan, 6, 44, 0) == R::TimedOut);
    assert(*Word(a) == 4);
    assert(arb.AddressWait(7, a, SyncArbiter::WaitType::DecrementAndLessThan, 4, 44, 0) == R::InvalidState);
    assert(*Word(a) == 4);
    assert(arb.AddressSignal(a, SyncArbiter::SignalType::IncrementIfEqual, 3, 1) == R::InvalidState);
    assert(arb.AddressSignal(a, SyncArbiter::SignalType::IncrementIfEqual, 4, 1) == R::Success);
    assert(*Word(a) == 5);
    // Modify by waiting count: nobody waiting -> value + 1.
    assert(arb.AddressSignal(a, SyncArbiter::SignalType::ModifyByWaitingCountIfEqual, 5, 1) == R::Success);
    assert(*Word(a) == 6);
    // Two waiting, wake one -> one other left, not fewer than count (1) -> value unchanged; wake all -> value - 2.
    std::vector<std::thread> ts;
    for (int i = 0; i < 2; ++i) ts.emplace_back([&] { arb.AddressWait(7, a, SyncArbiter::WaitType::Equal, 6, 44, -1); });
    while (arb.Waiting() < 2) std::this_thread::yield();
    assert(arb.AddressSignal(a, SyncArbiter::SignalType::ModifyByWaitingCountIfEqual, 6, 1) == R::Success);
    assert(*Word(a) == 6);
    while (arb.Waiting() != 1) std::this_thread::yield();
    assert(arb.AddressSignal(a, SyncArbiter::SignalType::ModifyByWaitingCountIfEqual, 6, 1) == R::Success);
    assert(*Word(a) == 5); // the last waiter: no others -> value - 1
    for (auto& t : ts) t.join();
    // Timed wait expires and leaves no waiter behind.
    assert(arb.AddressWait(7, a, SyncArbiter::WaitType::Equal, 5, 44, 5'000'000) == R::TimedOut);
    assert(arb.Waiting() == 0);
    assert(arb.AddressWait(7, 0x9000, SyncArbiter::WaitType::Equal, 0, 44, -1) == R::InvalidCurrentMemory);
    std::printf("address arbiter: kernel rules for every wait and signal type\n");
}

void TestCancel() {
    auto arb = MakeArbiter();
    constexpr uint64_t a = 0x1040;
    *Word(a) = 0;
    using R = SyncArbiter::Result;
    R got = R::Success;
    std::thread t{[&] { got = arb.AddressWait(42, a, SyncArbiter::WaitType::Equal, 0, 44, -1); }};
    while (arb.Waiting() < 1) std::this_thread::yield();
    arb.Cancel(42);
    t.join();
    assert(got == R::Cancelled && arb.Waiting() == 0);
    assert(arb.AddressWait(42, a, SyncArbiter::WaitType::Equal, 0, 44, -1) == R::Cancelled); // later waits end at once
    const auto t0 = std::chrono::steady_clock::now();
    assert(arb.Sleep(5, 10'000'000) == R::Success);
    assert(std::chrono::steady_clock::now() - t0 >= std::chrono::milliseconds(9));
    std::thread s{[&] { got = arb.Sleep(43, 10'000'000'000); }};
    std::this_thread::sleep_for(std::chrono::milliseconds(20));
    arb.Cancel(43);
    s.join();
    assert(got == R::Cancelled && arb.Waiting() == 0);
    std::printf("cancel: a terminating thread's wait or sleep ends\n");
}

} // namespace

int main() {
    TestMutex();
    TestConditionVariable();
    TestPriorityOrder();
    TestArbiterRules();
    TestCancel();
    assert(blocks.load() == unblocks.load());
    std::printf("sync_arbiter: all tests passed (%d blocks)\n", blocks.load());
    return 0;
}
