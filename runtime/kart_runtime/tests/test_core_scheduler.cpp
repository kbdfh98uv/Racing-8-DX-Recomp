// SPDX-License-Identifier: GPL-3.0-or-later
// Standalone test of KartRuntime::CoreScheduler (no test framework: exits non-zero with a message on failure).
#include <atomic>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <thread>
#include <vector>

#include "../core_scheduler.h"

using KartRuntime::CoreScheduler;
using namespace std::chrono_literals;

#define CHECK(cond)                                                                    \
    do {                                                                               \
        if (!(cond)) {                                                                 \
            std::fprintf(stderr, "FAILED %s:%d: %s\n", __FILE__, __LINE__, #cond);     \
            std::exit(1);                                                              \
        }                                                                              \
    } while (0)

// Many threads on few cores doing short bursts: never two running on one core.
static void OnePerCore() {
    constexpr int kCores = 3, kThreads = 24, kRounds = 400;
    CoreScheduler s{kCores};
    std::atomic<int> on_core[kCores]{};
    std::atomic<long> bursts{0};
    std::vector<std::thread> pool;
    for (int i = 0; i < kThreads; ++i) {
        pool.emplace_back([&, i] {
            auto t = s.Create(i % kCores, 40 + i % 5);
            for (int r = 0; r < kRounds; ++r) {
                s.Acquire(t.get());
                CHECK(on_core[t->Core()].fetch_add(1) == 0);
                for (int spin = 0; spin < 200; ++spin) std::atomic_signal_fence(std::memory_order_seq_cst);
                if (r % 7 == 0) {
                    on_core[t->Core()].fetch_sub(1);
                    s.Yield(t.get()); // may hand the core over and come back
                    CHECK(on_core[t->Core()].fetch_add(1) == 0);
                }
                CHECK(on_core[t->Core()].fetch_sub(1) == 1);
                bursts.fetch_add(1);
                s.Release(t.get());
            }
        });
    }
    for (auto& th : pool) th.join();
    CHECK(bursts.load() == static_cast<long>(kThreads) * kRounds);
    for (int c = 0; c < kCores; ++c) CHECK(s.Running(c) == nullptr);
}

// Waiters are served best priority first, then in arrival order.
static void PriorityOrder() {
    CoreScheduler s{1};
    auto holder = s.Create(0, 10);
    s.Acquire(holder.get());
    std::vector<int> order;
    std::mutex order_lock;
    std::vector<std::thread> pool;
    const int priorities[] = {50, 20, 50, 30, 20};
    for (int i = 0; i < 5; ++i) {
        pool.emplace_back([&, i] {
            auto t = s.Create(0, priorities[i]);
            s.Acquire(t.get());
            {
                std::scoped_lock lk{order_lock};
                order.push_back(i);
            }
            s.Release(t.get());
        });
        std::this_thread::sleep_for(30ms); // arrival order = i
    }
    CHECK(!s.PreemptRequested(holder.get())); // nobody waiting is better than priority 10
    s.Release(holder.get());
    for (auto& th : pool) th.join();
    const std::vector<int> want{1, 4, 3, 0, 2}; // 20 (first), 20 (second), 30, 50 (first), 50 (second)
    CHECK(order == want);
}

// A better-priority arrival asks the running thread to yield; an equal one does not, but Yield lets it in.
static void Preemption() {
    CoreScheduler s{1};
    auto low = s.Create(0, 40);
    s.Acquire(low.get());
    std::atomic<int> stage{0};
    std::thread high([&] {
        auto t = s.Create(0, 10);
        s.Acquire(t.get());
        stage = 1;
        s.Release(t.get());
    });
    while (!s.PreemptRequested(low.get())) std::this_thread::sleep_for(1ms);
    CHECK(stage == 0); // still waiting: preemption is a request
    s.Yield(low.get());
    CHECK(stage == 1); // the better thread ran before we came back
    CHECK(s.Running(0) == low.get());
    high.join();

    std::thread equal([&] {
        auto t = s.Create(0, 40);
        s.Acquire(t.get());
        stage = 2;
        s.Release(t.get());
    });
    std::this_thread::sleep_for(50ms);
    CHECK(!s.PreemptRequested(low.get()) && stage == 1);
    s.Yield(low.get()); // equal priority: takes its turn on a yield
    CHECK(stage == 2);
    s.Release(low.get());
    equal.join();
}

// Raising a waiter's priority above the running thread requests preemption; moving a waiter to an idle core runs it.
static void PriorityAndCoreChanges() {
    CoreScheduler s{2};
    auto a = s.Create(0, 30);
    s.Acquire(a.get());
    std::atomic<bool> ran{false};
    std::unique_ptr<CoreScheduler::Thread> b = s.Create(0, 50);
    std::thread other([&] {
        s.Acquire(b.get());
        ran = true;
        s.Release(b.get());
    });
    std::this_thread::sleep_for(50ms);
    CHECK(!ran && !s.PreemptRequested(a.get()));
    s.SetPriority(b.get(), 5);
    CHECK(s.PreemptRequested(a.get()));
    s.SetPriority(b.get(), 50);
    s.SetCore(b.get(), 1); // core 1 is idle: b runs there without a taking a break
    other.join();
    CHECK(ran && s.Running(0) == a.get());
    s.Release(a.get());
}

// Moving a RUNNING thread: it keeps its core (and reports it) until it yields, so no other thread executes with that core
// number meanwhile (the game indexes per-core buffers by it); after the yield it runs on the new core.
static void MoveRunningThread() {
    CoreScheduler s{2, true};
    auto a = s.Create(0, 30);
    s.Acquire(a.get());
    std::atomic<bool> b_ran{false};
    auto b = s.Create(0, 30); // same core, same priority: waits behind a
    std::thread other([&] {
        s.Acquire(b.get());
        b_ran = true;
        s.Release(b.get());
    });
    std::this_thread::sleep_for(50ms);
    s.SetCore(a.get(), 1);
    CHECK(s.PreemptRequested(a.get()));
    CHECK(a->Core() == 0 && s.Running(0) == a.get()); // still core 0's thread until it yields
    std::this_thread::sleep_for(50ms);
    CHECK(!b_ran); // core 0 was not handed on while a still ran
    s.Yield(a.get()); // the safe point: a moves to core 1 (idle), b gets core 0
    CHECK(a->Core() == 1 && s.Running(1) == a.get());
    other.join();
    CHECK(b_ran);
    // A move asked for while running, then a wait (Release): the next Acquire is on the new core.
    s.SetCore(a.get(), 0);
    s.Release(a.get());
    CHECK(a->Core() == 0);
    s.Acquire(a.get());
    CHECK(s.Running(0) == a.get());
    // A wait inside a host call (keep_core): the thread comes back to the same core; the move happens at its next yield.
    s.SetCore(a.get(), 1);
    s.Release(a.get(), true);
    CHECK(a->Core() == 0);
    s.Acquire(a.get());
    CHECK(s.Running(0) == a.get() && s.PreemptRequested(a.get()));
    s.Yield(a.get());
    CHECK(a->Core() == 1 && s.Running(1) == a.get());
    s.Release(a.get());
}

int main() {
    OnePerCore();
    PriorityOrder();
    Preemption();
    PriorityAndCoreChanges();
    MoveRunningThread();
    std::puts("core_scheduler: all tests passed");
    return 0;
}
