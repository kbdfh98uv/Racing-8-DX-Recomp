// SPDX-License-Identifier: GPL-3.0-or-later
#include "../aot_dispatch.h"

#include <atomic>
#include <cassert>
#include <cstdio>
#include <thread>

using D = KartRuntime::AotDispatch;
using S = D::Setup;
using R = D::Status;

namespace {
std::atomic<unsigned> main_calls{0}, sdk_calls{0};
void Main(void* state) { ++*static_cast<unsigned*>(state); }
void Sdk(void* state) { *static_cast<unsigned*>(state) += 10; }
void Slice(void*) {}
D::Block MainLookup(uint64_t pc) {
    main_calls.fetch_add(1, std::memory_order_relaxed);
    return pc == 0x1000 ? Main : nullptr;
}
D::Block SdkLookup(uint64_t pc) {
    sdk_calls.fetch_add(1, std::memory_order_relaxed);
    return pc == 0x3000 ? Sdk : nullptr;
}
constexpr D::Module MainModule{1, 0x1000, 0x100, MainLookup, Slice};
constexpr D::Module SdkModule{12, 0x3000, 0x100, SdkLookup, Slice};
constexpr D::ModuleMask Both = (1u << 1) | (1u << 12);

void ExpectFailure(D::Setup expected, D::ModuleMask mask, std::span<const D::Module> modules) {
    D dispatch;
    assert(dispatch.Configure(mask, modules) == expected);
    assert(dispatch.Resolve(0x1000).status == R::NotReady);
    const std::array valid{MainModule, SdkModule};
    assert(dispatch.Configure(Both, valid) == S::Ready);
}
}

int main() {
    const std::array modules{SdkModule, MainModule};
    ExpectFailure(S::BadExpectedSet, 0, modules);
    ExpectFailure(S::BadExpectedSet, 1u << 12, modules);
    ExpectFailure(S::BadExpectedSet, Both | (1u << 15), modules);
    ExpectFailure(S::WrongModuleSet, Both, std::span<const D::Module>{});
    ExpectFailure(S::WrongModuleSet, Both, std::array{MainModule});
    ExpectFailure(S::WrongModuleSet, 1u << 1, modules);
    ExpectFailure(S::DuplicateSlot, Both, std::array{MainModule, MainModule});
    auto bad = SdkModule;
    bad.slot = 13;
    ExpectFailure(S::InvalidSlot, Both, std::array{MainModule, bad});
    bad = SdkModule; bad.lookup = nullptr;
    ExpectFailure(S::MissingCallback, Both, std::array{MainModule, bad});
    bad = SdkModule; bad.slice = nullptr;
    ExpectFailure(S::MissingCallback, Both, std::array{MainModule, bad});
    for (const auto begin : {uint64_t{0}, uint64_t{0x3001}, UINT64_MAX - 3}) {
        bad = SdkModule; bad.code_begin = begin;
        ExpectFailure(S::InvalidRange, Both, std::array{MainModule, bad});
    }
    for (const auto size : {uint64_t{0}, uint64_t{3}}) {
        bad = SdkModule; bad.code_size = size;
        ExpectFailure(S::InvalidRange, Both, std::array{MainModule, bad});
    }
    bad = SdkModule; bad.code_begin = 0x1080;
    ExpectFailure(S::Overlap, Both, std::array{MainModule, bad});
    bad.code_begin = 0x1100;
    D adjacent;
    assert(adjacent.Configure(Both, std::array{MainModule, bad}) == S::Ready);
    assert(adjacent.Resolve(0x1100).status == R::MissingBlock);
    sdk_calls.store(0);

    D dispatch;
    assert(dispatch.Configure(Both, modules) == S::Ready);
    assert(dispatch.Configure(Both, modules) == S::AlreadyReady);
    unsigned state = 0;
    const auto main = dispatch.Resolve(0x1000);
    assert(main.status == R::Found && main.block == Main && main.slice == Slice);
    main.block(&state);
    const auto sdk = dispatch.Resolve(0x3000);
    assert(sdk.status == R::Found && sdk.block == Sdk);
    sdk.block(&state);
    assert(state == 11);
    for (const auto pc : {uint64_t{0x1100}, uint64_t{0x2000}, uint64_t{0x3100}}) {
        assert(dispatch.Resolve(pc).status == R::OutsideCode);
    }
    assert(dispatch.Resolve(0).status == R::NullTarget);
    assert(dispatch.Resolve(0x1001).status == R::Misaligned);
    assert(main_calls.load() == 1 && sdk_calls.load() == 1);
    const auto miss = dispatch.Resolve(0x1004);
    assert(miss.status == R::MissingBlock && !miss.block && !miss.slice);
    assert(main_calls.load() == 2 && sdk_calls.load() == 1);

    // Thread creation publishes the immutable table; independent guest states.
    std::array<std::thread, 4> workers;
    for (auto& worker : workers) {
        worker = std::thread([&] {
            unsigned local = 0;
            for (unsigned i = 0; i < 10000; ++i) {
                const auto a = dispatch.Resolve(0x1000);
                const auto b = dispatch.Resolve(0x3000);
                assert(a.status == R::Found && b.status == R::Found);
                a.block(&local);
                b.block(&local);
            }
            assert(local == 110000);
        });
    }
    for (auto& worker : workers) worker.join();
    assert(main_calls.load() == 40002 && sdk_calls.load() == 40001);
    std::puts("AOT dispatch: validation, native calls, misses and four readers passed");
}
