// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime: virtual CPU cores for host threads.
//
// On the console every game thread belongs to a core; at most one thread runs per core, the runnable thread with the best
// priority (lowest number) always runs, and equal priorities take turns only when the running one blocks or yields. Games rely on
// this (threads of one core share data without locks). Here every game thread is a real host thread, and this class decides which
// of them may execute game code:
//
//   Acquire(t)  the thread wants to run: returns when it is the running thread of its core
//   Release(t)  the thread stops running (it is about to wait, or it ended): the core goes to the best waiting thread
//   Yield(t)    lets waiting threads of the same or better priority run first, then continues
//   PreemptRequested(t)  true when a better-priority thread waits for t's core: t should Yield at its next safe point
//
// No dependencies beyond the standard library; see README.md.
#pragma once

#include <atomic>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <memory>
#include <mutex>
#include <vector>

namespace KartRuntime {

class CoreScheduler {
public:
    class Thread {
    public:
        int Core() const { return core; }
        int Priority() const { return priority; }

    private:
        friend class CoreScheduler;
        int core = 0;
        int priority = 0;
        bool waiting = false;         ///< in its core's wait list
        bool granted = false;         ///< it is the running thread of its core
        int pending_core = -1;        ///< a move asked for while it ran: done when it next yields or releases
        std::uint64_t order = 0;      ///< arrival order among equal priorities
        std::atomic<bool> preempt{false};
        std::condition_variable wake;
    };

    /// `defer_running_moves`: a running thread moved to another core keeps its core until it yields or waits (the runtime's own
    /// kernel, where each thread has its own code runner). Without it the old core is handed on at once and the thread queues for
    /// the new one: what the emulated kernel's native threads need, whose registers live in the per-core runner of the core they
    /// entered a system call on (moving them mid-call handed one thread's registers to another: a jump to 0 after a lock wait).
    explicit CoreScheduler(int core_count, bool defer_running_moves = false)
        : cores(static_cast<std::size_t>(core_count)), defer_moves{defer_running_moves} {}

    /// Called (with the scheduler's lock held: keep it short, do not call back in) when a running thread is asked to yield, so
    /// the owner can interrupt whatever that thread is executing. Optional.
    void SetPreemptCallback(std::function<void(Thread*)> fn) { on_preempt = std::move(fn); }

    /// A new thread for `core` with `priority` (lower = runs first). Not running yet.
    std::unique_ptr<Thread> Create(int core, int priority) {
        auto t = std::make_unique<Thread>();
        t->core = core;
        t->priority = priority;
        return t;
    }

    void Acquire(Thread* t) {
        std::unique_lock lk{lock};
        Enqueue(t);
        Dispatch(t->core);
        t->wake.wait(lk, [t] { return t->granted; });
    }

    /// `keep_core`: the thread comes back to the same core (a wait inside a host call, while the core's code runner is still in
    /// use by that call); a pending move is then done at its next yield instead.
    void Release(Thread* t, bool keep_core = false) {
        std::scoped_lock lk{lock};
        ReleaseLocked(t, keep_core);
    }

    void Yield(Thread* t) {
        std::unique_lock lk{lock};
        t->preempt.store(false, std::memory_order_relaxed);
        if (t->pending_core < 0 && !BetterOrEqualWaiter(t)) return;
        ReleaseLocked(t);
        Enqueue(t);
        Dispatch(t->core);
        t->wake.wait(lk, [t] { return t->granted; });
    }

    bool PreemptRequested(const Thread* t) const { return t->preempt.load(std::memory_order_relaxed); }

    /// Changes take effect at once: a waiting thread is re-sorted, a running one may get a preemption request.
    void SetPriority(Thread* t, int priority) {
        std::scoped_lock lk{lock};
        t->priority = priority;
        Dispatch(t->core);
    }

    /// Moves a thread to another core. A running thread keeps its core (and reports it) until it next releases or yields - it is
    /// asked to with PreemptRequested - and moves then; a waiting one waits for the new core.
    ///
    /// The running case must not hand the old core on while the thread still executes: the game keeps per-core data indexed by
    /// nn::os::GetCurrentCoreNumber (a per-core buffer at race start), and two threads executing with one core number shared it
    /// (memory corruption, a garbage object passed to the graphics driver, a crash ~40 s into a race).
    void SetCore(Thread* t, int core) {
        std::scoped_lock lk{lock};
        const int old = t->core;
        if (t->granted && defer_moves) {
            t->pending_core = old == core ? -1 : core;
            if (t->pending_core >= 0) RequestPreempt(t);
            return;
        }
        if (old == core) return;
        if (t->waiting) {
            Remove(cores[static_cast<std::size_t>(old)].waiting, t);
            t->core = core;
            cores[static_cast<std::size_t>(core)].waiting.push_back(t);
            Dispatch(core);
        } else if (t->granted) {
            // Leave the old core now and queue for the new one; the thread itself blocks at its next Yield/Acquire.
            cores[static_cast<std::size_t>(old)].running = nullptr;
            t->granted = false;
            t->core = core;
            Enqueue(t);
            RequestPreempt(t);
            Dispatch(old);
            Dispatch(core);
        } else {
            t->core = core;
        }
    }

    /// The running thread of a core (null when idle). For diagnostics and tests.
    const Thread* Running(int core) {
        std::scoped_lock lk{lock};
        return cores[static_cast<std::size_t>(core)].running;
    }

private:
    struct CoreState {
        Thread* running = nullptr;
        std::vector<Thread*> waiting;
    };

    static void Remove(std::vector<Thread*>& list, Thread* t) {
        for (auto it = list.begin(); it != list.end(); ++it) {
            if (*it == t) {
                list.erase(it);
                return;
            }
        }
    }

    void Enqueue(Thread* t) {
        t->waiting = true;
        t->granted = false;
        t->order = ++arrivals;
        cores[static_cast<std::size_t>(t->core)].waiting.push_back(t);
    }

    static bool Before(const Thread* a, const Thread* b) {
        return a->priority != b->priority ? a->priority < b->priority : a->order < b->order;
    }

    Thread* Best(CoreState& c) {
        Thread* best = nullptr;
        for (Thread* w : c.waiting)
            if (!best || Before(w, best)) best = w;
        return best;
    }

    bool BetterOrEqualWaiter(const Thread* t) {
        for (const Thread* w : cores[static_cast<std::size_t>(t->core)].waiting)
            if (w->priority <= t->priority) return true;
        return false;
    }

    /// Gives an idle core to its best waiter; asks a running thread to yield when a better one waits.
    void Dispatch(int core) {
        CoreState& c = cores[static_cast<std::size_t>(core)];
        Thread* best = Best(c);
        if (!best) return;
        if (!c.running) {
            Remove(c.waiting, best);
            best->waiting = false;
            best->granted = true;
            best->preempt.store(false, std::memory_order_relaxed);
            c.running = best;
            best->wake.notify_one();
            if (best->pending_core >= 0) RequestPreempt(best); // a move still to do (it came back here after a host wait)
            best = Best(c);
            if (!best) return;
        }
        if (best->priority < c.running->priority) RequestPreempt(c.running);
    }

    void RequestPreempt(Thread* t) {
        if (t->preempt.exchange(true, std::memory_order_relaxed)) return;
        if (on_preempt) on_preempt(t);
    }

    void ReleaseLocked(Thread* t, bool keep_core = false) {
        CoreState& c = cores[static_cast<std::size_t>(t->core)];
        if (t->waiting) { // moved to another core while running, or released before it was granted
            Remove(c.waiting, t);
            t->waiting = false;
        }
        if (c.running == t) c.running = nullptr;
        t->granted = false;
        t->preempt.store(false, std::memory_order_relaxed);
        Dispatch(t->core);
        if (t->pending_core >= 0 && !keep_core) { // the move asked for while it ran
            t->core = t->pending_core;
            t->pending_core = -1;
        }
    }

    std::mutex lock;
    std::vector<CoreState> cores;
    std::uint64_t arrivals = 0;
    std::function<void(Thread*)> on_preempt;
    const bool defer_moves;
};

} // namespace KartRuntime
