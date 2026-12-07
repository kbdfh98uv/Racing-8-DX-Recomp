// SPDX-License-Identifier: GPL-3.0-or-later
// Tests for handle_table.h: bounded capacity, stale-handle rejection across slot reuse, malformed handles, generation wrap, and
// concurrent use.
#include "../handle_table.h"

#include <atomic>
#include <cstdio>
#include <cstdlib>
#include <set>
#include <thread>
#include <vector>

using KartRuntime::HandleTable;

namespace {

int failures = 0;

#define CHECK(cond)                                                              \
    do {                                                                         \
        if (!(cond)) {                                                           \
            std::fprintf(stderr, "%s:%d: CHECK failed: %s\n", __FILE__, __LINE__, #cond); \
            ++failures;                                                          \
        }                                                                        \
    } while (0)

struct Obj {
    int value;
};

using Table = HandleTable<Obj>;

std::shared_ptr<Obj> Make(int v) { return std::make_shared<Obj>(Obj{v}); }

void TestBasicAddGetClose() {
    Table t{8};
    auto h = t.Add(Make(7));
    CHECK(h.has_value());
    CHECK(Table::HandleBit & *h);
    CHECK((*h & 0xC0000000u) == Table::HandleBit);
    auto o = t.Get(*h);
    CHECK(o && o->value == 7);
    CHECK(t.Size() == 1);
    CHECK(t.Close(*h));
    CHECK(!t.Get(*h));
    CHECK(t.Size() == 0);
    CHECK(!t.Close(*h)); // double close
}

void TestNullAndZeroRejected() {
    Table t{4};
    CHECK(!t.Add(nullptr).has_value());
    CHECK(!t.Get(0));
    CHECK(!t.Close(0));
    CHECK(t.Size() == 0);
}

void TestCapacityIsBounded() {
    Table t{3};
    CHECK(t.Capacity() == 3);
    auto a = t.Add(Make(1));
    auto b = t.Add(Make(2));
    auto c = t.Add(Make(3));
    CHECK(a && b && c);
    CHECK(!t.Add(Make(4)).has_value()); // exhausted: explicit failure, no growth
    CHECK(t.Size() == 3);
    CHECK(t.Close(*b));
    auto d = t.Add(Make(5)); // a freed slot is reusable
    CHECK(d.has_value());
    CHECK(!t.Add(Make(6)).has_value());
}

void TestCapacityClampedToEncodableMax() {
    Table t{1u << 20};
    CHECK(t.Capacity() == Table::MaxCapacity);
}

void TestStaleHandleRejectedAfterSlotReuse() {
    Table t{1};
    auto old_h = t.Add(Make(1));
    CHECK(old_h.has_value());
    CHECK(t.Close(*old_h));
    auto new_h = t.Add(Make(2)); // same slot, new generation
    CHECK(new_h.has_value());
    CHECK(*new_h != *old_h);
    CHECK(!t.Get(*old_h)); // the old handle must not alias the new object
    CHECK(!t.Close(*old_h));
    auto o = t.Get(*new_h);
    CHECK(o && o->value == 2);
}

void TestMalformedHandlesRejected() {
    Table t{4};
    auto h = t.Add(Make(9));
    CHECK(h.has_value());
    CHECK(!t.Get(*h & ~Table::HandleBit));          // bit 30 clear: a plain (emulated-kernel) handle
    CHECK(!t.Get(*h | 0x20000000u));                // reserved bit 29 set
    CHECK(!t.Close(*h | 0x20000000u));
    CHECK(!t.Get(*h | 0x80000000u));                // top bit set
    CHECK(!t.Get(Table::HandleBit));                // index 0
    CHECK(!t.Get(Table::HandleBit | 0x7FFFu));      // index beyond capacity
    CHECK(t.Get(*h));                               // the real handle still works
}

void TestGenerationWrapSkipsZero() {
    Table t{1};
    std::set<uint32_t> seen;
    uint32_t live = 0;
    uint32_t first = 0;
    // Cycle one slot through every generation and past the wrap.
    for (uint32_t i = 0; i < Table::GenMask + 5; ++i) {
        auto h = t.Add(Make(static_cast<int>(i)));
        CHECK(h.has_value());
        const uint32_t gen = (*h >> Table::IndexBits) & Table::GenMask;
        CHECK(gen != 0);
        if (i < Table::GenMask) CHECK(seen.insert(gen).second);
        if (i == 0) first = *h;
        if (i == Table::GenMask) CHECK(*h == first); // finite generation space
        live = *h;
        CHECK(t.Close(*h));
    }
    CHECK(!t.Get(live));
    CHECK(t.Size() == 0);
}

void TestCloseAllInvalidatesEverything() {
    Table t{4};
    std::vector<uint32_t> hs;
    for (int i = 0; i < 4; ++i) hs.push_back(*t.Add(Make(i)));
    t.CloseAll();
    CHECK(t.Size() == 0);
    for (uint32_t h : hs) CHECK(!t.Get(h));
    auto again = t.Add(Make(42));
    CHECK(again.has_value());
    CHECK(t.Size() == 1);
}

void TestConcurrentAddClose() {
    constexpr int threads = 4;
    constexpr int rounds = 2000;
    Table t{64};
    std::atomic<int> bad{0};
    std::vector<std::thread> pool;
    for (int n = 0; n < threads; ++n) {
        pool.emplace_back([&t, &bad, n] {
            for (int i = 0; i < rounds; ++i) {
                auto h = t.Add(Make(n * rounds + i));
                if (!h) continue; // table momentarily full: fine
                auto o = t.Get(*h);
                if (!o || o->value != n * rounds + i) bad.fetch_add(1);
                if (!t.Close(*h)) bad.fetch_add(1);
                if (t.Get(*h)) bad.fetch_add(1);
            }
        });
    }
    for (auto& th : pool) th.join();
    CHECK(bad.load() == 0);
    CHECK(t.Size() == 0);
}


void TestPlainHandleMode() {
    Table t{4};
    auto live = t.Add(Make(1));
    CHECK(live.has_value());
    CHECK(!t.SetPlainHandles()); // cannot switch while handles are live
    CHECK(t.Close(*live));
    CHECK(t.SetPlainHandles());
    CHECK(t.HandleBitValue() == 0);
    auto h = t.Add(Make(77));
    CHECK(h.has_value());
    CHECK((*h & Table::ReservedMask) == 0); // bit 30 clear for SDK lock-word waiters flag
    CHECK(t.OwnsFormat(*h));
    CHECK(!t.OwnsFormat(*h | Table::HandleBit));
    CHECK(!t.Get(*h | Table::HandleBit));
    CHECK(!t.Get(*h | 0x20000000u));
    CHECK(!t.Get(*h | 0x80000000u));
    CHECK(t.Get(*h)->value == 77);
    CHECK(t.Close(*h));
    CHECK(!t.Get(*h));
    auto h2 = t.Add(Make(88));
    CHECK(h2.has_value() && *h2 != *h && (*h2 & Table::ReservedMask) == 0);
    CHECK(!t.Get(*h));
}

} // namespace

int main() {
    TestBasicAddGetClose();
    TestNullAndZeroRejected();
    TestCapacityIsBounded();
    TestCapacityClampedToEncodableMax();
    TestStaleHandleRejectedAfterSlotReuse();
    TestMalformedHandlesRejected();
    TestGenerationWrapSkipsZero();
    TestCloseAllInvalidatesEverything();
    TestConcurrentAddClose();
    TestPlainHandleMode();
    if (failures) {
        std::fprintf(stderr, "test_handle_table: %d failure(s)\n", failures);
        return EXIT_FAILURE;
    }
    std::puts("test_handle_table: ok");
    return EXIT_SUCCESS;
}
