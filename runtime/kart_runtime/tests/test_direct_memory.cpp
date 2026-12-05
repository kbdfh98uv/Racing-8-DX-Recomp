// SPDX-License-Identifier: GPL-3.0-or-later
// kart_runtime test: direct memory's fault handler on a small arena.
#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "../direct_memory.h"

#if defined(__linux__) && defined(__x86_64__)
namespace {
constexpr std::uint64_t kSize = 64 * 0x1000;
constexpr std::uint64_t kMapped = 50 * 0x1000; // one game page that exists, read-only

bool IsMapped(std::uint64_t address) {
    return (address & ~std::uint64_t{0xfff}) == kMapped;
}

#define CHECK(x)                                                                                                                 \
    do {                                                                                                                         \
        if (!(x)) {                                                                                                              \
            std::printf("FAILED %s:%d: %s\n", __FILE__, __LINE__, #x);                                                           \
            std::exit(1);                                                                                                        \
        }                                                                                                                        \
    } while (0)
} // namespace

int main() {
    using namespace KartRuntime::DirectMemory;
    auto* arena = static_cast<std::uint8_t*>(mmap(nullptr, kSize, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0));
    CHECK(arena != MAP_FAILED);
    CHECK(mmap(arena + kMapped, 0x1000, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0) != MAP_FAILED);
    arena[kMapped + 5] = 42;
    CHECK(mprotect(arena + kMapped, 0x1000, PROT_READ) == 0);
    CHECK(Install(arena, kSize, &IsMapped));
    volatile std::uint8_t* mem = arena;
    Stats& stats = GetStats();

    // Reads of unmapped memory give zeros; the page faults once.
    volatile std::uint64_t* null_object = reinterpret_cast<volatile std::uint64_t*>(arena + 0x100);
    CHECK(*null_object == 0);
    CHECK(null_object[1] == 0);
    CHECK(stats.unmapped_reads.load() == 1);
    CHECK(stats.last_unmapped.load() == 0x100);

    // Writes to unmapped memory are dropped, on a page read before and on a fresh one.
    *null_object = 0x1234;
    CHECK(*null_object == 0);
    mem[3 * 0x1000 + 7] = 9;
    CHECK(mem[3 * 0x1000 + 7] == 0);
    CHECK(stats.unmapped_writes.load() == 2);

    // A write across two unmapped pages: both halves dropped.
    *reinterpret_cast<volatile std::uint64_t*>(arena + 5 * 0x1000 - 4) = ~std::uint64_t{0}; // unaligned on purpose (x86)
    for (int i = -4; i < 4; ++i) CHECK(mem[5 * 0x1000 + i] == 0);
    CHECK(stats.unmapped_writes.load() == 4);

    // A page that keeps taking writes becomes a sink: the writes stop faulting, and ZeroSinks empties it.
    const std::uint64_t writes_before = stats.unmapped_writes.load();
    for (int i = 0; i < 1000; ++i) mem[20 * 0x1000 + (i & 0xff)] = static_cast<std::uint8_t>(i | 1);
    CHECK(stats.sink_pages.load() == 1);
    CHECK(stats.unmapped_writes.load() - writes_before <= 16);
    CHECK(mem[20 * 0x1000 + 5] != 0);
    ZeroSinks();
    for (int i = 0; i < 256; ++i) CHECK(mem[20 * 0x1000 + i] == 0);
    mem[20 * 0x1000 + 9] = 3; // still a sink: no fault, emptied again
    ZeroSinks();
    CHECK(mem[20 * 0x1000 + 9] == 0);
    CHECK(stats.sink_pages.load() == 1);

    // A writer walking upwards through unmapped memory: the sink range grows ahead of it, so almost no write faults, and it
    // stops at the mapped page (which is opened, not swallowed).
    const std::uint64_t walk_before = stats.unmapped_writes.load();
    for (std::uint64_t a = 21 * 0x1000; a < 40 * 0x1000; a += 4) *reinterpret_cast<volatile std::uint32_t*>(arena + a) = 0xdead;
    CHECK(stats.unmapped_writes.load() - walk_before < 200);
    ZeroSinks();
    for (std::uint64_t a = 21 * 0x1000; a < 40 * 0x1000; a += 0x400) CHECK(mem[a] == 0);
    CHECK(mem[kMapped + 5] == 42);

    // A mapped page the game may not write is opened, and keeps its contents and the write.
    mem[kMapped + 6] = 7;
    CHECK(mem[kMapped + 5] == 42 && mem[kMapped + 6] == 7);
    CHECK(stats.opened_pages.load() == 1);
    CHECK(stats.last_opened.load() == kMapped + 6);
    std::printf("test_direct_memory: ok\n");
    return 0;
}
#else
int main() {
    std::printf("test_direct_memory: skipped (no fault handler on this platform)\n");
    return KartRuntime::DirectMemory::Install(nullptr, 0, nullptr) ? 1 : 0;
}
#endif
