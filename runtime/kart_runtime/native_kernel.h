// SPDX-License-Identifier: GPL-3.0-or-later
// kart-recomp runtime: the kernel objects a game sees through handles - service sessions, events - and waiting on them
// (docs/NATIVE_ENGINE.md, "native services").
//
// Handles: backed by HandleTable<KernelObject> (bounded capacity, generational validation). Next to the emulated kernel,
// handles carry bit 30 so they can live beside emulated kernel handles (`IsNative`). In standalone GameKernel mode
// (`SetPlainHandles`), bit 30 is clear so the SDK's lock-word waiters flag works properly.
// Sessions: a session leads to one service object, or - after ConvertToDomain - to a table of objects addressed by id
// ("domain"), as on the console. Requests are answered synchronously on the calling thread with transactional handle/object
// rollback on failure or handle exhaustion.
// Events: the readable side of a console event: signalled by its service, cleared by ResetSignal (or by the service), waited
// on with WaitSynchronization together with other events.
//
// Standard library only (tests: tests/test_native_kernel.cpp).
#pragma once

#include <algorithm>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <string>
#include <type_traits>
#include <vector>

#include "handle_table.h"
#include "hipc.h"

namespace KartRuntime {

// Result codes (module 1 = kernel).
namespace KernelResult {
constexpr uint32_t Success = 0;
constexpr uint32_t OutOfHandles = 0xCE01; // 1 | (103 << 9)
constexpr uint32_t TimedOut = 0xEA01;
constexpr uint32_t Cancelled = 0xEC01;
constexpr uint32_t OutOfRange = 0xEE01;
constexpr uint32_t InvalidHandle = 0xE401;
constexpr uint32_t InvalidState = 0xFA01;
constexpr uint32_t SessionClosed = 0xF601;
} // namespace KernelResult

/// Result codes of the service framework (module 10 = cmif).
namespace CmifResult {
constexpr uint32_t UnknownCommand = 0x25A0A; // 10 | (301 << 9)
constexpr uint32_t InvalidObject = 0x1A80A;  // 10 | (212 << 9)
} // namespace CmifResult

enum class ObjectType { Event, Service, Session, SharedMemory, Thread, TransferMemory, Other };

/// Objects behind handles. Types are told apart by `Type()` (the engine builds without RTTI).
class KernelObject : public std::enable_shared_from_this<KernelObject> {
public:
    virtual ~KernelObject() = default;
    virtual const char* Kind() const = 0;
    virtual ObjectType Type() const = 0;
    virtual bool IsWaitable() const { return false; }
};

class NativeKernel;

/// A waitable object (events).
class Waitable : public KernelObject {
public:
    bool IsSignaled() const;
    bool IsWaitable() const override { return true; }

protected:
    friend class NativeKernel;
    friend class Event;
    explicit Waitable(NativeKernel& k) : kernel{k} {}
    NativeKernel& kernel;
    bool signaled = false; ///< guarded by the kernel's wait lock
};

/// The readable side of an event, plus Signal/Clear for its service.
class Event : public Waitable {
public:
    explicit Event(NativeKernel& k, std::string n = {}) : Waitable{k}, name{std::move(n)} {}
    const char* Kind() const override { return "event"; }
    static constexpr ObjectType StaticType = ObjectType::Event;
    ObjectType Type() const override { return StaticType; }
    void Signal();
    void Clear();
    const std::string name;
};

class Service;

/// What a service sees of one request: the parsed message, guest memory, and the reply it fills in.
class Context {
public:
    Context(NativeKernel& k, const Hipc::Request& r) : kernel{k}, request{r}, args{r.data} {}
    NativeKernel& kernel;
    const Hipc::Request& request;
    Hipc::Args args;
    Hipc::Reply reply;
    uint32_t Command() const { return request.command; }
    uint64_t Pid() const { return request.pid; }

    template <typename T>
    T Pop() { return args.Pop<T>(); }
    template <typename T>
    void Push(const T& v) { reply.Push(v); }
    void SetResult(uint32_t r) { reply.result = r; }

    /// An input buffer: A (mapped) or X (pointer) number `i` - the "auto select" rule: whichever has a size.
    std::vector<uint8_t> ReadBuffer(size_t i = 0) const;
    /// An output buffer: B (mapped) or C (receive list) number `i`; returns how many bytes were written.
    size_t WriteBuffer(const void* src, size_t size, size_t i = 0);
    size_t WriteBufferSize(size_t i = 0) const;
    uint64_t ReadBufferAddress(size_t i = 0) const;

    /// A new interface object: a domain object id when the session is a domain, otherwise a new session (move handle).
    /// On failure (e.g. handle table exhaustion), marks `allocation_failed` and sets `KernelResult::OutOfHandles`;
    /// SendSyncRequest rolls back all handles/objects allocated during this request.
    void PushInterface(std::shared_ptr<Service> s);
    /// A copy handle to `o` (events, shared memory). On failure, marks `allocation_failed` for rollback.
    void PushCopyObject(std::shared_ptr<KernelObject> o);
    /// An interface object passed in by the client: a domain object id, or a session handle (move) on a plain session.
    std::shared_ptr<Service> InputObject(size_t i = 0);
    void PushMoveHandle(uint32_t h) { reply.move_handles.push_back(h); }
    void PushCopyHandle(uint32_t h) { reply.copy_handles.push_back(h); }

    // Set by the kernel while it runs the request.
    struct SessionState* session = nullptr;
    bool domain = false;

    // Transactional tracking for IPC rollback on exhaustion or error result.
    std::vector<uint32_t> allocated_handles;
    std::vector<uint32_t> allocated_domain_objects;
    bool allocation_failed = false;
};

/// A service object (an IPC interface). Commands by id; unknown ones answer "unknown command".
class Service : public KernelObject {
public:
    using Handler = std::function<void(Context&)>;
    explicit Service(std::string n) : name{std::move(n)} {}
    const char* Kind() const override { return "service"; }
    static constexpr ObjectType StaticType = ObjectType::Service;
    ObjectType Type() const override { return StaticType; }
    const std::string name;

    void Handle(Context& ctx) {
        std::unique_lock lk{mutex, std::defer_lock};
        if (serialize) lk.lock();
        if (const auto it = handlers.find(ctx.Command()); it != handlers.end()) {
            ctx.SetResult(0);
            if (on_call) on_call(name, ctx.Command());
            it->second(ctx);
            ++calls;
            if (ctx.reply.result != 0 && on_error) on_error(name, ctx.Command(), ctx.reply.result);
        } else {
            ctx.SetResult(CmifResult::UnknownCommand);
            ++unknown;
            if (on_unknown) on_unknown(name, ctx.Command());
        }
    }
    void On(uint32_t cmd, Handler h) { handlers[cmd] = std::move(h); }
    /// A command that only answers success (the game only needs the call to succeed).
    void Ok(uint32_t cmd) { handlers[cmd] = [](Context&) {}; }
    bool Has(uint32_t cmd) const { return handlers.contains(cmd); }

    uint64_t calls = 0, unknown = 0;
    bool serialize = true; ///< one request at a time (the console's services are single-threaded per session)
    static inline std::function<void(const std::string&, uint32_t)> on_unknown, on_call;
    /// A command that answered an error result (diagnostics).
    static inline std::function<void(const std::string&, uint32_t, uint32_t)> on_error;

private:
    std::mutex mutex;
    std::map<uint32_t, Handler> handlers;
};

struct SessionState {
    static constexpr size_t MaxDomainObjects = 4096;
    std::shared_ptr<Service> target;     ///< plain session
    bool domain = false;
    std::map<uint32_t, std::shared_ptr<Service>> objects; ///< domain objects by id
    uint32_t next_object = 1;
    bool closed = false;
    std::mutex mutex;
};

/// A client session handle's object.
class Session : public KernelObject {
public:
    explicit Session(std::shared_ptr<SessionState> s) : state{std::move(s)} {}
    const char* Kind() const override { return "session"; }
    static constexpr ObjectType StaticType = ObjectType::Session;
    ObjectType Type() const override { return StaticType; }
    std::shared_ptr<SessionState> state;
};

class NativeKernel {
public:
    static constexpr uint32_t DefaultHandleCapacity = 4096;

    struct Hooks {
        std::function<bool(uint64_t addr, void* out, size_t n)> read;        ///< guest memory
        std::function<bool(uint64_t addr, const void* in, size_t n)> write;  ///< guest memory
        std::function<void()> before_block, after_block; ///< a thread is about to wait / has stopped waiting
        std::function<uint64_t()> process_id;            ///< the calling thread's process id (the kernel sends it, not the game)
    };
    explicit NativeKernel(Hooks h, uint32_t handle_capacity = DefaultHandleCapacity)
        : hooks{std::move(h)}, table{handle_capacity, HandleBit} {}

    /// Runs `f` (a host call that may block, e.g. a socket receive) as a wait of the calling thread, so the scheduler lets other
    /// game threads run on its core meanwhile.
    template <typename F>
    auto Blocking(F&& f) {
        if (hooks.before_block) hooks.before_block();
        struct After {
            const Hooks& h;
            ~After() { if (h.after_block) h.after_block(); }
        } after{hooks};
        return f();
    }

    /// Next to the emulated kernel, runtime handles carry bit 30 so the two kinds can be told apart (IsNative). As the game's only
    /// kernel (GameKernel) they must not: the SDK's lock words keep the owner thread's handle and use bit 30 as their "waiters"
    /// flag, so a handle with bit 30 makes every lock look unowned and contended (SetPlainHandles; bit 30 is clear).
    static constexpr uint32_t HandleBit = HandleTable<KernelObject>::HandleBit;
    static bool IsNative(uint32_t handle) { return (handle & 0xC0000000u) == HandleBit; }
    bool SetPlainHandles() {
        if (!table.SetPlainHandles()) return false;
        handle_bit = 0;
        return true;
    }
    bool Owns(uint32_t handle) const { return table.OwnsFormat(handle); }

    // ---- bounded generational handle table
    std::optional<uint32_t> TryAdd(std::shared_ptr<KernelObject> o) {
        return table.Add(std::move(o));
    }
    uint32_t Add(std::shared_ptr<KernelObject> o) {
        return TryAdd(std::move(o)).value_or(0);
    }
    std::shared_ptr<KernelObject> Get(uint32_t handle) const {
        return table.Get(handle);
    }
    template <typename T>
    std::shared_ptr<T> GetAs(uint32_t handle) const {
        std::shared_ptr<KernelObject> o = Get(handle);
        if (!o) return nullptr;
        if constexpr (std::is_same_v<T, Waitable>) {
            if (!o->IsWaitable()) return nullptr;
        } else {
            if (o->Type() != T::StaticType) return nullptr;
        }
        return std::static_pointer_cast<T>(o);
    }
    bool Close(uint32_t handle) {
        return table.Close(handle);
    }
    /// The process is gone: every object behind a handle is released (services finish their work, e.g. the audio renderer).
    void CloseAll() {
        table.CloseAll();
    }
    size_t HandleCount() const {
        return table.Size();
    }
    size_t HandleCapacity() const {
        return table.Capacity();
    }

    /// A new session to `service`: the client handle, or nullopt if `service` is null or the handle table is full.
    std::optional<uint32_t> TryOpenSession(std::shared_ptr<Service> service) {
        if (!service) return std::nullopt;
        auto st = std::make_shared<SessionState>();
        st->target = std::move(service);
        return TryAdd(std::make_shared<Session>(std::move(st)));
    }
    uint32_t OpenSession(std::shared_ptr<Service> service) {
        return TryOpenSession(std::move(service)).value_or(0);
    }

    /// SendSyncRequest on one of our sessions: reads the message at `msg` (0x100 bytes, host copy of the thread's TLS), answers
    /// it, writes the reply back. Rolls back allocated handles/domain objects on failure or handle exhaustion.
    uint32_t SendSyncRequest(uint32_t handle, uint8_t* msg) {
        const auto session = GetAs<Session>(handle);
        if (!session) return KernelResult::InvalidHandle;
        SessionState& st = *session->state;
        bool domain = false;
        bool is_closed = false;
        {
            std::scoped_lock lk{st.mutex};
            domain = st.domain;
            is_closed = st.closed;
        }
        Hipc::Request req = Hipc::Request::Parse(msg, domain);
        if (!req.valid) return KernelResult::InvalidState;
        if (req.has_pid && hooks.process_id) req.pid = hooks.process_id();
        if (req.type == Hipc::Type::Close) {
            // The server side goes; the client closes its handle itself afterwards (CloseHandle), as on the console.
            std::shared_ptr<Service> gone;
            std::map<uint32_t, std::shared_ptr<Service>> gone_objects;
            {
                std::scoped_lock lk{st.mutex};
                gone = std::move(st.target);
                gone_objects.swap(st.objects);
                st.closed = true;
            }
            Hipc::Reply{}.Write(msg, false);
            return KernelResult::Success;
        }
        if (is_closed) return KernelResult::SessionClosed;
        Context ctx{*this, req};
        ctx.session = &st;
        ctx.domain = domain && req.has_domain;
        if (req.type == Hipc::Type::Control || req.type == Hipc::Type::ControlWithContext) {
            HandleControl(ctx, handle, st);
            RollbackIfFailed(ctx, st);
            ctx.reply.Write(msg, false);
            return KernelResult::Success;
        }
        std::shared_ptr<Service> target;
        if (domain) {
            std::scoped_lock lk{st.mutex};
            if (req.has_domain && req.domain_command == Hipc::DomainCommand::CloseObject) {
                std::shared_ptr<Service> gone; // released after the lock
                if (auto it = st.objects.find(req.object_id); it != st.objects.end()) {
                    gone = std::move(it->second);
                    st.objects.erase(it);
                }
                Hipc::Reply r;
                r.Write(msg, false);
                return KernelResult::Success;
            }
            if (const auto it = st.objects.find(req.object_id); it != st.objects.end()) target = it->second;
        } else {
            std::scoped_lock lk{st.mutex};
            target = st.target;
        }
        if (!target) {
            ctx.SetResult(CmifResult::InvalidObject);
            if (on_invalid_object) on_invalid_object(handle, req.object_id, req.command, domain);
        } else {
            target->Handle(ctx);
        }
        RollbackIfFailed(ctx, st);
        ctx.reply.Write(msg, ctx.domain);
        return KernelResult::Success;
    }

    // ---- waiting
    /// WaitSynchronization: index of a signalled object, or TimedOut / Cancelled. timeout_ns < 0: forever; 0: poll.
    uint32_t WaitAny(uint64_t thread_id, const std::vector<std::shared_ptr<Waitable>>& objs, int64_t timeout_ns, int32_t* out_index) {
        using Clock = std::chrono::steady_clock;
        const auto deadline = timeout_ns > 0 ? Clock::now() + std::chrono::nanoseconds(timeout_ns) : Clock::time_point::max();
        std::unique_lock lk{wait_mutex};
        if (cancel_pending.erase(thread_id) || terminated.contains(thread_id)) return KernelResult::Cancelled;
        for (size_t i = 0; i < objs.size(); ++i) {
            if (objs[i]->signaled) {
                *out_index = static_cast<int32_t>(i);
                return KernelResult::Success;
            }
        }
        if (timeout_ns == 0) return KernelResult::TimedOut;
        Waiter me;
        me.thread_id = thread_id;
        for (const auto& o : objs) waiters[o.get()].push_back(&me);
        by_thread[thread_id] = &me;
        uint32_t result = KernelResult::TimedOut;
        if (hooks.before_block) {
            lk.unlock();
            hooks.before_block();
            lk.lock();
        }
        for (;;) {
            if (me.cancelled) {
                result = KernelResult::Cancelled;
                break;
            }
            bool found = false;
            for (size_t i = 0; i < objs.size(); ++i) {
                if (objs[i]->signaled) {
                    *out_index = static_cast<int32_t>(i);
                    result = KernelResult::Success;
                    found = true;
                    break;
                }
            }
            if (found) break;
            if (deadline == Clock::time_point::max()) {
                me.cv.wait(lk);
            } else if (me.cv.wait_until(lk, deadline) == std::cv_status::timeout) {
                // One last look, then give up.
                for (size_t i = 0; i < objs.size(); ++i)
                    if (objs[i]->signaled) {
                        *out_index = static_cast<int32_t>(i);
                        result = KernelResult::Success;
                        found = true;
                        break;
                    }
                if (!found) result = me.cancelled ? KernelResult::Cancelled : KernelResult::TimedOut;
                break;
            }
        }
        for (const auto& o : objs) {
            auto& list = waiters[o.get()];
            list.erase(std::remove(list.begin(), list.end(), &me), list.end());
            if (list.empty()) waiters.erase(o.get());
        }
        by_thread.erase(thread_id);
        lk.unlock();
        if (hooks.after_block) hooks.after_block();
        return result;
    }

    /// CancelSynchronization: the thread's current wait ends with Cancelled; when it is not waiting, its next wait does (unless
    /// `remember` is false: then the caller keeps that state itself). True when a wait was ended.
    bool CancelWait(uint64_t thread_id, bool remember = true) {
        std::scoped_lock lk{wait_mutex};
        if (const auto it = by_thread.find(thread_id); it != by_thread.end()) {
            it->second->cancelled = true;
            it->second->cv.notify_one();
            return true;
        }
        if (remember) cancel_pending.insert(thread_id);
        return false;
    }
    /// A thread that is being terminated: end its wait, and every later one, at once.
    void Terminate(uint64_t thread_id) {
        std::scoped_lock lk{wait_mutex};
        terminated.insert(thread_id);
        if (const auto it = by_thread.find(thread_id); it != by_thread.end()) {
            it->second->cancelled = true;
            it->second->cv.notify_one();
        }
    }
    size_t Waiting() {
        std::scoped_lock lk{wait_mutex};
        return by_thread.size();
    }

    /// A request named an object the session does not have (diagnostics).
    std::function<void(uint32_t handle, uint32_t object, uint32_t command, bool domain)> on_invalid_object;

    bool Read(uint64_t addr, void* out, size_t n) { return hooks.read && hooks.read(addr, out, n); }
    bool Write(uint64_t addr, const void* in, size_t n) { return hooks.write && hooks.write(addr, in, n); }

private:
    friend class Waitable;
    friend class Event;
    struct Waiter {
        uint64_t thread_id = 0;
        bool cancelled = false;
        std::condition_variable cv;
    };

    void SetSignaled(Waitable* o, bool s) {
        std::scoped_lock lk{wait_mutex};
        o->signaled = s;
        if (!s) return;
        if (const auto it = waiters.find(o); it != waiters.end())
            for (Waiter* w : it->second) w->cv.notify_one();
    }

    void RollbackIfFailed(Context& ctx, SessionState& st) {
        if (!ctx.allocation_failed && ctx.reply.result == 0) return;
        for (const uint32_t h : ctx.allocated_handles) Close(h);
        ctx.allocated_handles.clear();
        if (!ctx.allocated_domain_objects.empty()) {
            std::vector<std::shared_ptr<Service>> dropped;
            dropped.reserve(ctx.allocated_domain_objects.size());
            {
                std::scoped_lock lk{st.mutex};
                for (const uint32_t id : ctx.allocated_domain_objects) {
                    if (auto it = st.objects.find(id); it != st.objects.end()) {
                        dropped.push_back(std::move(it->second));
                        st.objects.erase(it);
                    }
                }
            }
            ctx.allocated_domain_objects.clear();
        }
        ctx.reply.move_handles.clear();
        ctx.reply.copy_handles.clear();
        ctx.reply.out_objects.clear();
        if (ctx.allocation_failed) {
            ctx.reply.data.clear();
            if (ctx.reply.result == 0) ctx.reply.result = KernelResult::OutOfHandles;
        }
    }

    void HandleControl(Context& ctx, uint32_t handle, SessionState& st) {
        switch (static_cast<Hipc::Control>(ctx.Command())) {
        case Hipc::Control::ConvertToDomain: {
            std::scoped_lock lk{st.mutex};
            uint32_t id = 0;
            if (!st.domain) {
                st.domain = true;
                id = st.next_object++;
                st.objects[id] = st.target;
            }
            ctx.Push<uint32_t>(id);
            break;
        }
        case Hipc::Control::Clone:
        case Hipc::Control::CloneEx: {
            // A second client handle to the same session (same domain table).
            const auto obj = Get(handle);
            const auto cloned = TryAdd(obj);
            if (!cloned) {
                ctx.allocation_failed = true;
                ctx.SetResult(KernelResult::OutOfHandles);
                break;
            }
            ctx.allocated_handles.push_back(*cloned);
            ctx.PushMoveHandle(*cloned);
            break;
        }
        case Hipc::Control::QueryPointerBufferSize:
            ctx.Push<uint16_t>(0x8000);
            break;
        default:
            ctx.SetResult(CmifResult::UnknownCommand);
            break;
        }
    }

    Hooks hooks;
    uint32_t handle_bit = HandleBit;
    HandleTable<KernelObject> table;

    std::mutex wait_mutex;
    std::map<const Waitable*, std::vector<Waiter*>> waiters;
    std::map<uint64_t, Waiter*> by_thread;
    std::set<uint64_t> cancel_pending, terminated;
};

inline bool Waitable::IsSignaled() const { return signaled; }
inline void Event::Signal() { kernel.SetSignaled(this, true); }
inline void Event::Clear() { kernel.SetSignaled(this, false); }

inline std::vector<uint8_t> Context::ReadBuffer(size_t i) const {
    const Hipc::Buffer* b = nullptr;
    if (i < request.a.size() && request.a[i].size) b = &request.a[i];
    else if (i < request.x.size()) b = &request.x[i];
    if (!b) return {};
    std::vector<uint8_t> out(b->size);
    if (!out.empty() && !kernel.Read(b->address, out.data(), out.size())) out.clear();
    return out;
}
inline uint64_t Context::ReadBufferAddress(size_t i) const {
    if (i < request.a.size() && request.a[i].size) return request.a[i].address;
    return i < request.x.size() ? request.x[i].address : 0;
}
inline size_t Context::WriteBufferSize(size_t i) const {
    if (i < request.b.size() && request.b[i].size) return request.b[i].size;
    return i < request.c.size() ? request.c[i].size : 0;
}
inline size_t Context::WriteBuffer(const void* src, size_t size, size_t i) {
    const Hipc::Buffer* b = nullptr;
    if (i < request.b.size() && request.b[i].size) b = &request.b[i];
    else if (i < request.c.size()) b = &request.c[i];
    if (!b) return 0;
    size = std::min<size_t>(size, b->size);
    return size && kernel.Write(b->address, src, size) ? size : 0;
}
inline void Context::PushInterface(std::shared_ptr<Service> s) {
    if (!s) {
        allocation_failed = true;
        SetResult(KernelResult::InvalidHandle);
        return;
    }
    if (domain && session) {
        std::scoped_lock lk{session->mutex};
        if (session->objects.size() >= SessionState::MaxDomainObjects) {
            allocation_failed = true;
            SetResult(KernelResult::OutOfHandles);
            return;
        }
        uint32_t id = session->next_object++;
        if (id == 0) id = session->next_object++;
        while (session->objects.contains(id)) {
            id = session->next_object++;
            if (id == 0) id = session->next_object++;
        }
        session->objects[id] = std::move(s);
        allocated_domain_objects.push_back(id);
        reply.out_objects.push_back(id);
    } else {
        const auto h = kernel.TryOpenSession(std::move(s));
        if (!h) {
            allocation_failed = true;
            SetResult(KernelResult::OutOfHandles);
            return;
        }
        allocated_handles.push_back(*h);
        reply.move_handles.push_back(*h);
    }
}
inline std::shared_ptr<Service> Context::InputObject(size_t i) {
    if (domain && session) {
        if (i >= request.input_objects.size()) return nullptr;
        std::scoped_lock lk{session->mutex};
        const auto it = session->objects.find(request.input_objects[i]);
        return it == session->objects.end() ? nullptr : it->second;
    }
    if (i >= request.move_handles.size()) return nullptr;
    const auto s = kernel.GetAs<Session>(request.move_handles[i]);
    if (!s) return nullptr;
    std::scoped_lock lk{s->state->mutex};
    return s->state->target;
}
inline void Context::PushCopyObject(std::shared_ptr<KernelObject> o) {
    const auto h = kernel.TryAdd(std::move(o));
    if (!h) {
        allocation_failed = true;
        SetResult(KernelResult::OutOfHandles);
        return;
    }
    allocated_handles.push_back(*h);
    reply.copy_handles.push_back(*h);
}

} // namespace KartRuntime
