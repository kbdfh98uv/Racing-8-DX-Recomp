// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for kart_runtime/hipc.h and native_kernel.h: messages laid out as the console SDK writes them (the same layout libnx's
// cmif.h documents), sessions, domains, buffers, events and waits.
#include "../native_kernel.h"

#include <cassert>
#include <cstdio>
#include <thread>

using namespace KartRuntime;

namespace {

std::vector<uint8_t> guest(0x10000);

NativeKernel MakeKernel() {
    return NativeKernel{{
        [](uint64_t a, void* out, size_t n) {
            if (a < 0x1000 || a + n > 0x1000 + guest.size()) return false;
            std::memcpy(out, guest.data() + (a - 0x1000), n);
            return true;
        },
        [](uint64_t a, const void* in, size_t n) {
            if (a < 0x1000 || a + n > 0x1000 + guest.size()) return false;
            std::memcpy(guest.data() + (a - 0x1000), in, n);
            return true;
        },
        {},
        {},
        [] { return uint64_t{0x51}; },
    }};
}

/// A request as the SDK builds it (libnx cmifMakeRequest layout).
struct Builder {
    uint32_t w[64]{};
    size_t i = 2;
    uint32_t type = 4;
    std::vector<uint32_t> copies;
    bool pid = false;
    std::vector<std::pair<uint64_t, uint32_t>> xs, as, bs, cs;
    std::vector<uint8_t> args;
    bool domain = false;
    uint32_t object = 0;
    uint8_t domain_cmd = 1;
    uint32_t cmd = 0;

    void Build(uint8_t* msg) {
        std::memset(w, 0, sizeof(w));
        i = 2;
        w[0] = type | (uint32_t(xs.size()) << 16) | (uint32_t(as.size()) << 20) | (uint32_t(bs.size()) << 24);
        if (pid || !copies.empty()) {
            w[1] |= 1u << 31;
            w[i++] = (pid ? 1 : 0) | uint32_t(copies.size() << 1);
            if (pid) i += 2;
            for (auto h : copies) w[i++] = h;
        }
        for (auto [addr, size] : xs) {
            w[i++] = (size << 16) | (uint32_t((addr >> 36) & 7) << 6) | (uint32_t((addr >> 32) & 15) << 12);
            w[i++] = uint32_t(addr);
        }
        for (auto* list : {&as, &bs})
            for (auto [addr, size] : *list) {
                w[i++] = size;
                w[i++] = uint32_t(addr);
                w[i++] = (uint32_t((addr >> 36) & 7) << 2) | (uint32_t((addr >> 32) & 15) << 28);
            }
        const size_t raw = i;
        size_t p = (i + 3) & ~size_t{3};
        const size_t payload = 16 + args.size();
        if (domain) {
            w[p] = domain_cmd | (uint32_t(payload) << 16);
            w[p + 1] = object;
            p += 4;
        }
        w[p] = Hipc::MagicIn;
        w[p + 2] = cmd;
        if (!args.empty()) std::memcpy(&w[p + 4], args.data(), args.size());
        const size_t end = p + 4 + (args.size() + 3) / 4;
        w[1] |= uint32_t(end - raw + 4);
        if (!cs.empty()) {
            w[1] |= uint32_t(cs.size() == 1 ? 2 : cs.size() + 2) << 10;
            size_t c = raw + (w[1] & 0x3FF);
            for (auto [addr, size] : cs) {
                w[c++] = uint32_t(addr);
                w[c++] = uint32_t(addr >> 32) | (size << 16);
            }
        }
        std::memcpy(msg, w, sizeof(w));
    }
};

/// Reads a reply as the SDK does (libnx cmifParseResponse): result, values, handles, out objects.
struct Parsed {
    uint32_t result = 0;
    std::vector<uint32_t> copies, moves, objects;
    const uint8_t* values = nullptr;
};
Parsed ParseReply(const uint8_t* msg, bool domain, size_t value_size, size_t objects) {
    uint32_t w[64];
    std::memcpy(w, msg, sizeof(w));
    Parsed r;
    size_t i = 2;
    if (w[1] >> 31) {
        const uint32_t h = w[i++];
        for (uint32_t k = 0; k < ((h >> 1) & 15); ++k) r.copies.push_back(w[i++]);
        for (uint32_t k = 0; k < ((h >> 5) & 15); ++k) r.moves.push_back(w[i++]);
    }
    i = (i + 3) & ~size_t{3};
    if (domain) {
        assert(w[i] == objects);
        i += 4;
    }
    assert(w[i] == Hipc::MagicOut);
    r.result = w[i + 2];
    r.values = msg + (i + 4) * 4;
    for (size_t k = 0; k < objects; ++k) r.objects.push_back(w[i + 4 + (value_size + 3) / 4 + k]);
    return r;
}

void TestMessages() {
    NativeKernel k = MakeKernel();
    auto svc = std::make_shared<Service>("test");
    svc->On(7, [](Context& ctx) {
        const auto a = ctx.Pop<uint32_t>();
        const auto b = ctx.Pop<uint64_t>(); // 8-aligned: skips 4 bytes of padding
        ctx.Push<uint64_t>(a + b);
    });
    svc->On(8, [](Context& ctx) { // echo the input buffer into the output buffer, reversed
        auto in = ctx.ReadBuffer(0);
        std::reverse(in.begin(), in.end());
        ctx.Push<uint32_t>(static_cast<uint32_t>(ctx.WriteBuffer(in.data(), in.size(), 0)));
    });
    const uint32_t h = k.OpenSession(svc);
    assert(NativeKernel::IsNative(h) && !NativeKernel::IsNative(0x0001'8001));

    uint8_t msg[0x100];
    Builder b;
    b.cmd = 7;
    b.args = {5, 0, 0, 0, 0, 0, 0, 0, 10, 0, 0, 0, 0, 0, 0, 0};
    b.Build(msg);
    assert(k.SendSyncRequest(h, msg) == 0);
    auto r = ParseReply(msg, false, 8, 0);
    uint64_t v = 0;
    std::memcpy(&v, r.values, 8);
    assert(r.result == 0 && v == 15);

    // X in, C out (pointer buffers), and A in, B out (mapped buffers) through the same "auto" accessors.
    std::memcpy(guest.data() + 0x100, "abcdef", 6);
    for (int mapped = 0; mapped < 2; ++mapped) {
        Builder c;
        c.cmd = 8;
        if (mapped) {
            c.as = {{0x1100, 6}};
            c.bs = {{0x1200, 16}};
        } else {
            c.xs = {{0x1100, 6}};
            c.cs = {{0x1200, 16}};
        }
        c.Build(msg);
        assert(k.SendSyncRequest(h, msg) == 0);
        r = ParseReply(msg, false, 4, 0);
        uint32_t n = 0;
        std::memcpy(&n, r.values, 4);
        assert(r.result == 0 && n == 6 && std::memcmp(guest.data() + 0x200, "fedcba", 6) == 0);
        std::memset(guest.data() + 0x200, 0, 6);
    }

    // Values sit at their natural alignment.
    svc->On(10, [](Context& ctx) {
        ctx.Push<uint8_t>(1);
        ctx.Push<uint32_t>(6);
    });
    Builder ab;
    ab.cmd = 10;
    ab.Build(msg);
    assert(k.SendSyncRequest(h, msg) == 0);
    r = ParseReply(msg, false, 8, 0);
    assert(r.values[0] == 1 && r.values[4] == 6);

    // The process id is the kernel's, whatever the message holds.
    svc->On(9, [](Context& ctx) { ctx.Push<uint64_t>(ctx.Pid()); });
    Builder pb;
    pb.cmd = 9;
    pb.pid = true;
    pb.Build(msg);
    assert(k.SendSyncRequest(h, msg) == 0);
    r = ParseReply(msg, false, 8, 0);
    std::memcpy(&v, r.values, 8);
    assert(v == 0x51);

    b.cmd = 99;
    b.Build(msg);
    assert(k.SendSyncRequest(h, msg) == 0);
    assert(ParseReply(msg, false, 0, 0).result == CmifResult::UnknownCommand);
    assert(svc->unknown == 1);
    std::printf("messages: arguments, pointer and mapped buffers, unknown commands\n");
}

void TestDomains() {
    NativeKernel k = MakeKernel();
    auto root = std::make_shared<Service>("root");
    auto child_calls = std::make_shared<int>(0);
    root->On(0, [child_calls](Context& ctx) {
        auto child = std::make_shared<Service>("child");
        child->On(1, [child_calls](Context& c) {
            ++*child_calls;
            c.Push<uint32_t>(0xC0FFEE);
        });
        ctx.PushInterface(child);
    });
    const uint32_t h = k.OpenSession(root);
    uint8_t msg[0x100];

    // Plain session: the interface comes back as a move handle to a new session.
    Builder b;
    b.cmd = 0;
    b.Build(msg);
    k.SendSyncRequest(h, msg);
    auto r = ParseReply(msg, false, 0, 0);
    assert(r.result == 0 && r.moves.size() == 1 && NativeKernel::IsNative(r.moves[0]));
    Builder c;
    c.cmd = 1;
    c.Build(msg);
    k.SendSyncRequest(r.moves[0], msg);
    r = ParseReply(msg, false, 4, 0);
    assert(r.result == 0 && *child_calls == 1);

    // Control: convert to domain, query pointer buffer size.
    Builder ctl;
    ctl.type = 5;
    ctl.cmd = 0;
    ctl.Build(msg);
    k.SendSyncRequest(h, msg);
    r = ParseReply(msg, false, 4, 0);
    uint32_t root_id = 0;
    std::memcpy(&root_id, r.values, 4);
    assert(r.result == 0 && root_id == 1);
    ctl.cmd = 3;
    ctl.Build(msg);
    k.SendSyncRequest(h, msg);
    assert(ParseReply(msg, false, 2, 0).result == 0);

    // Domain: the interface comes back as an object id after the values.
    Builder d;
    d.domain = true;
    d.object = root_id;
    d.cmd = 0;
    d.Build(msg);
    k.SendSyncRequest(h, msg);
    r = ParseReply(msg, true, 0, 1);
    assert(r.result == 0 && r.objects.size() == 1 && r.objects[0] == 2 && r.moves.empty());
    d.object = r.objects[0];
    d.cmd = 1;
    d.Build(msg);
    k.SendSyncRequest(h, msg);
    r = ParseReply(msg, true, 4, 0);
    uint32_t v = 0;
    std::memcpy(&v, r.values, 4);
    assert(r.result == 0 && v == 0xC0FFEE && *child_calls == 2);
    // Close the object; a request to it then fails.
    d.domain_cmd = 2;
    d.Build(msg);
    k.SendSyncRequest(h, msg);
    d.domain_cmd = 1;
    d.Build(msg);
    k.SendSyncRequest(h, msg);
    assert(ParseReply(msg, true, 0, 0).result == CmifResult::InvalidObject);

    // Close message on the session: the service side goes, the handle stays until CloseHandle.
    const size_t before = k.HandleCount();
    Builder close;
    close.type = 2;
    close.Build(msg);
    assert(k.SendSyncRequest(h, msg) == 0);
    assert(k.HandleCount() == before && k.Get(h));
    d.Build(msg);
    assert(k.SendSyncRequest(h, msg) == KernelResult::SessionClosed);
    assert(k.Close(h) && k.HandleCount() == before - 1 && !k.Get(h));
    std::printf("domains: sessions, object ids, control messages, close\n");
}

void TestEvents() {
    NativeKernel k = MakeKernel();
    auto e1 = std::make_shared<Event>(k, "a"), e2 = std::make_shared<Event>(k, "b");
    int32_t index = -1;
    assert(k.WaitAny(1, {e1, e2}, 0, &index) == KernelResult::TimedOut);
    e2->Signal();
    assert(k.WaitAny(1, {e1, e2}, -1, &index) == 0 && index == 1);
    assert(k.WaitAny(1, {e1, e2}, -1, &index) == 0 && index == 1); // stays signalled until cleared
    e2->Clear();
    // A signal from another thread wakes the waiter.
    std::thread t{[&] {
        while (k.Waiting() == 0) std::this_thread::yield();
        e1->Signal();
    }};
    assert(k.WaitAny(1, {e1, e2}, -1, &index) == 0 && index == 0);
    t.join();
    e1->Clear();
    // Timeout.
    const auto t0 = std::chrono::steady_clock::now();
    assert(k.WaitAny(1, {e1}, 10'000'000, &index) == KernelResult::TimedOut);
    assert(std::chrono::steady_clock::now() - t0 >= std::chrono::milliseconds(9));
    // Cancel: during the wait, and before it (the next wait ends at once).
    uint32_t got = 0;
    std::thread w{[&] { got = k.WaitAny(5, {e1}, -1, &index); }};
    while (k.Waiting() == 0) std::this_thread::yield();
    k.CancelWait(5);
    w.join();
    assert(got == KernelResult::Cancelled);
    k.CancelWait(6);
    assert(k.WaitAny(6, {e1}, -1, &index) == KernelResult::Cancelled);
    assert(k.WaitAny(6, {e1}, 0, &index) == KernelResult::TimedOut);
    k.Terminate(7);
    assert(k.WaitAny(7, {e1}, -1, &index) == KernelResult::Cancelled);
    // Handles for events.
    const uint32_t h = k.Add(e1);
    assert(k.GetAs<Event>(h) == e1 && !k.GetAs<Session>(h));
    assert(k.Close(h) && !k.Close(h));
    assert(k.Waiting() == 0);
    std::printf("events: signal, clear, wait any, timeout, cancel, terminate\n");
}


void TestHandleExhaustionAndIpcRollback() {
    NativeKernel k{{
        [](uint64_t a, void* out, size_t n) {
            if (a < 0x1000 || a + n > 0x1000 + guest.size()) return false;
            std::memcpy(out, guest.data() + (a - 0x1000), n);
            return true;
        },
        [](uint64_t a, const void* in, size_t n) {
            if (a < 0x1000 || a + n > 0x1000 + guest.size()) return false;
            std::memcpy(guest.data() + (a - 0x1000), in, n);
            return true;
        },
        {},
        {},
        [] { return uint64_t{0x51}; },
    }, 3}; // capacity = 3 handles total
    assert(k.HandleCapacity() == 3);

    auto e1 = std::make_shared<Event>(k, "e1");
    auto e2 = std::make_shared<Event>(k, "e2");
    auto svc = std::make_shared<Service>("bounded");
    svc->On(1, [&](Context& ctx) {
        ctx.PushCopyObject(e1); // succeeds (slot 2 of 3)
        ctx.PushCopyObject(e2); // succeeds (slot 3 of 3)
        ctx.PushCopyObject(e1); // fails: table exhausted -> must roll back BOTH e1 and e2
    });
    svc->On(2, [&](Context& ctx) {
        ctx.PushCopyObject(e1); // succeeds, then handler sets explicit error -> must roll back e1
        ctx.SetResult(0x1234);
    });

    const uint32_t sess = k.OpenSession(svc);
    assert(sess != 0 && k.HandleCount() == 1);

    uint8_t msg[0x100]{};
    Builder b;
    b.cmd = 1;
    b.Build(msg);
    assert(k.SendSyncRequest(sess, msg) == KernelResult::Success);
    auto r = ParseReply(msg, false, 0, 0);
    assert(r.result == KernelResult::OutOfHandles);
    assert(r.copies.empty() && r.moves.empty());
    assert(k.HandleCount() == 1); // no leaked handles!

    // Handler error also rolls back allocated handles.
    Builder b2;
    b2.cmd = 2;
    b2.Build(msg);
    assert(k.SendSyncRequest(sess, msg) == KernelResult::Success);
    r = ParseReply(msg, false, 0, 0);
    assert(r.result == 0x1234 && r.copies.empty());
    assert(k.HandleCount() == 1);

    // Fill remaining 2 slots, then test Control::Clone exhaustion.
    const uint32_t h2 = k.Add(e1);
    const uint32_t h3 = k.Add(e2);
    assert(h2 != 0 && h3 != 0 && k.HandleCount() == 3);
    assert(!k.TryAdd(e1).has_value());
    assert(!k.TryOpenSession(svc).has_value());

    Builder clone_req;
    clone_req.type = static_cast<uint32_t>(Hipc::Type::Control);
    clone_req.cmd = static_cast<uint32_t>(Hipc::Control::Clone);
    clone_req.Build(msg);
    assert(k.SendSyncRequest(sess, msg) == KernelResult::Success);
    r = ParseReply(msg, false, 0, 0);
    assert(r.result == KernelResult::OutOfHandles && r.moves.empty());
    assert(k.HandleCount() == 3);

    // Domain session rollback: domain object allocated before failing PushCopyObject must be removed from domain table.
    Builder conv;
    conv.type = static_cast<uint32_t>(Hipc::Type::Control);
    conv.cmd = static_cast<uint32_t>(Hipc::Control::ConvertToDomain);
    conv.Build(msg);
    assert(k.SendSyncRequest(sess, msg) == KernelResult::Success);
    r = ParseReply(msg, false, 4, 0);
    uint32_t root_id = 0;
    std::memcpy(&root_id, r.values, 4);
    assert(root_id == 1);

    auto child = std::make_shared<Service>("child");
    child->Ok(99);
    svc->On(3, [&](Context& ctx) {
        ctx.PushInterface(child); // allocates domain object id 2
        ctx.PushCopyObject(e1);   // fails: handle table full -> must roll back domain object id 2
    });
    Builder dreq;
    dreq.domain = true;
    dreq.object = root_id;
    dreq.cmd = 3;
    dreq.Build(msg);
    assert(k.SendSyncRequest(sess, msg) == KernelResult::Success);
    r = ParseReply(msg, true, 0, 0);
    assert(r.result == KernelResult::OutOfHandles && r.objects.empty() && r.copies.empty());

    // Confirm domain object id 2 was rolled back and is not reachable.
    Builder dprobe;
    dprobe.domain = true;
    dprobe.object = 2;
    dprobe.cmd = 99;
    dprobe.Build(msg);
    assert(k.SendSyncRequest(sess, msg) == KernelResult::Success);
    r = ParseReply(msg, true, 0, 0);
    assert(r.result == CmifResult::InvalidObject);

    assert(k.Close(h2) && k.Close(h3) && k.Close(sess));
    assert(k.HandleCount() == 0);
    std::printf("exhaustion & rollback: bounded handles, plain/domain IPC rollback, clone exhaustion\n");
}

void TestPlainHandleModeInKernel() {
    NativeKernel k = MakeKernel();
    assert(k.SetPlainHandles());
    auto svc = std::make_shared<Service>("plain");
    svc->Ok(5);
    const uint32_t h = k.OpenSession(svc);
    assert(h != 0 && !NativeKernel::IsNative(h) && (h & 0xE0000000u) == 0 && k.Owns(h));
    uint8_t msg[0x100]{};
    Builder b;
    b.cmd = 5;
    b.Build(msg);
    assert(k.SendSyncRequest(h, msg) == KernelResult::Success);
    auto r = ParseReply(msg, false, 0, 0);
    assert(r.result == 0);
    assert(k.Close(h) && !k.Get(h));
    std::printf("plain handles: SDK lock-word compatible handles in NativeKernel\n");
}

} // namespace

int main() {
    TestMessages();
    TestDomains();
    TestEvents();
    TestHandleExhaustionAndIpcRollback();
    TestPlainHandleModeInKernel();
    std::printf("native_kernel: all tests passed\n");
    return 0;
}
