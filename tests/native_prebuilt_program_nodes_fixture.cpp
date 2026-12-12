// SPDX-License-Identifier: GPL-3.0-or-later
#include <algorithm>
#include <array>
#include <cassert>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <map>
#include <set>
#include <string>
#include <string_view>
#include <thread>
#include <vector>
#include <unordered_set>
#include <memory>
#include <optional>

using u32 = std::uint32_t;
using u64 = std::uint64_t;
using TextureTable = std::array<std::array<u64, 32>, 6>;
struct ProgramEntry {
    bool ok{}, speculative{};
    u64 identity{};
    std::string error;
    std::vector<u32> payload;
    std::array<u64, 12> metadata{};
};
enum class Op { BindProgram, BindTexture, Draw };
struct Command {
    Op op{};
    unsigned stage{}, index{};
    u64 handle{};
    std::vector<u64> keys;
    const auto& Shaders() const { return keys; }
};
namespace Tegra::Texture { struct TICEntry { u32 id; }; }
struct FrameCommand { const Command* cmd; };
struct Frame { std::vector<FrameCommand> commands; };

namespace LowSpec {
template <class Job> void RunJobs(size_t count, unsigned workers, Job job) {
    if (workers < 2) {
        for (size_t i=0;i<count;++i) job(i);
        return;
    }
    std::vector<std::thread> threads;
    for (unsigned j=0;j<workers;++j)
        threads.emplace_back([=] { for (size_t i=j;i<count;i+=workers) job(i); });
    for (auto& thread:threads) thread.join();
}
}
struct Renderer {
    std::map<std::vector<u64>, ProgramEntry> programs;
    unsigned program_failures{}, speculation_misses{};
    ProgramEntry* last_program = nullptr;
    unsigned worker_count = 4;
    struct Profile {
        enum { PrebuildTextures };
        struct Scope { explicit Scope(Profile&, int) {} };
    } prof;
#include "native_prefetch_bitmap.inc"
    size_t discovery_calls = 0;
    std::vector<u32> prefetch_order;
    unsigned prefetch_passes = 0;
    template <class T, class S> void QueueTexturePrefetch(u32 id, T& jobs, S& keys) {
        ++discovery_calls;
        if (keys.insert(id).second) jobs.emplace_back(id, Tegra::Texture::TICEntry{id});
    }
    template <class T> void PrefetchTextures(const T& jobs) {
        ++prefetch_passes;
        for (const auto& [key, tic] : jobs) {
            assert(key==tic.id);
            prefetch_order.push_back(tic.id);
        }
    }
    unsigned BoundedMemorySetting(const char*, unsigned, unsigned) const { return worker_count; }
    bool SpeculationHolds(const ProgramEntry&, const std::vector<u64>&, const TextureTable&) const { return false; }
    void DestroyProgram(ProgramEntry&) {}
    static ProgramEntry BuildProgram(const std::vector<u64>& key, const TextureTable& textures) {
        assert(key.size()==2);
        ProgramEntry result;
        result.ok=(key[0] % 7 != 0);
        result.identity=key[0];
        result.payload={static_cast<u32>(key[1]),static_cast<u32>(textures[0][0])};
        return result;
    }
#include "native_prebuilt_program_nodes.inc"
};

int main(int argc, char** argv) {
    const unsigned repeats=argc>1 ? static_cast<unsigned>(std::atoi(argv[1])) : 1;
    const unsigned count=argc>2 ? static_cast<unsigned>(std::atoi(argv[2])) : 513;
    const unsigned workers=argc>3 ? static_cast<unsigned>(std::atoi(argv[3])) : 4;
    std::vector<Command> commands;
    commands.reserve(count*7);
    for (unsigned i=1;i<=count;++i) {
        commands.push_back({Op::BindTexture,0,0,100+i/8,{}});
        commands.push_back({Op::BindProgram,0,0,0,{i,i*9u}});
        commands.push_back({Op::Draw,0,0,0,{}});
        commands.push_back({Op::Draw,0,0,0,{}});
        commands.push_back({Op::BindProgram,0,0,0,{i,i*9u}});
        commands.push_back({Op::BindTexture,0,0,200+i/8,{}});
        commands.push_back({Op::Draw,0,0,0,{}});
    }
    Frame f;
    std::vector<u32> expected_prefetch;
    std::set<u32> seen;
    for(const auto& c:commands) {
        f.commands.push_back({&c});
        if (c.op==Op::BindTexture && seen.insert(c.handle).second) expected_prefetch.push_back(c.handle);
    }
    const bool no_prefetch = std::getenv("KARTRECOMP_NATIVE_NOPREFETCH") != nullptr;
    u64 total=0;
    size_t discoveries=0;
    const auto begin=std::chrono::steady_clock::now();
    for(unsigned repeat=0;repeat<repeats;++repeat) {
        Renderer renderer;
        renderer.worker_count=workers;
        renderer.PrebuildPrograms(f);
        const bool did_build=count>=2 && !std::getenv("KARTRECOMP_NATIVE_NOPARALLEL");
        assert(renderer.programs.size()==(did_build ? count : 0));
        assert(renderer.program_failures==(did_build ? count/7 : 0));
        for(const auto& [key,entry]:renderer.programs) {
            assert(entry.identity==key[0] && entry.ok==(key[0]%7 != 0));
            assert(entry.payload[0]==key[1]);
            assert(entry.payload[1]==100+key[0]/8);
            total+=entry.identity+entry.payload[1];
        }
        renderer.PrebuildPrograms(f);
        assert(renderer.programs.size()==(did_build ? count : 0));
        assert(renderer.program_failures==(did_build ? count/7 : 0));
        if (no_prefetch) {
            assert(renderer.discovery_calls==0 && renderer.prefetch_passes==0 && renderer.prefetch_order.empty());
        } else {
            assert(renderer.discovery_calls==expected_prefetch.size()*2 && renderer.prefetch_passes==2);
            assert(renderer.prefetch_order.size()==expected_prefetch.size()*2);
            assert(std::equal(expected_prefetch.begin(),expected_prefetch.end(),renderer.prefetch_order.begin()));
            assert(std::equal(expected_prefetch.begin(),expected_prefetch.end(),
                              renderer.prefetch_order.begin()+expected_prefetch.size()));
        }
        discoveries+=renderer.discovery_calls;
    }
    std::cout << std::chrono::duration<double,std::micro>(std::chrono::steady_clock::now()-begin).count()/repeats
              << " us/frame walk; checksum=" << total << "; discoveries=" << discoveries << '\n';
}
